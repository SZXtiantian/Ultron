"""LADDER plugin exposing only sensor readings and Cartesian actuator commands on a local socket."""
import json
import os
from pathlib import Path
import socket
import time
import uuid

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation


class Device:
    def __init__(self, arm, out, root):
        from sys import path
        path.insert(0,str(root.parent/"src/Ultron/agentic/adapters"))
        from control_cost import interpolation_steps
        self.interpolation_steps=interpolation_steps
        self.settle_history=[]
        self.horizon=int(os.environ.get("ULTRON_LADDER_HORIZON","0")) or None
        self.arm = arm
        self.out = out
        self.root = root
        self.snapshots = {}
        pose = np.asarray(arm.observation['eef_pose'])
        self.home_rotation = Rotation.from_matrix(pose[:3,:3])
        self.offset = self.home_rotation.inv().apply([0.,0.,-arm._config.tool_offset_m])
        self.command = pose.copy()
        self.yaw_rad = 0.0
        self.pitch_rad = 0.0
        self.gripper_command = float(arm._gripper)

    def measured(self):
        flange = np.asarray(self.arm.observation['eef_pose'], dtype=float)
        rotation = Rotation.from_matrix(flange[:3,:3])
        return flange[:3,3] + rotation.apply(self.offset), rotation

    def step(self, tip, rotation):
        self.command[:3,:3] = rotation.as_matrix()
        self.command[:3,3] = tip - rotation.apply(self.offset)
        self.arm.step(self.command, self.gripper_command)

    def drive(self, target, yaw, pitch=0., orientation=None, speed=1.):
        # LADDER GPT-Policy trajectory sampling, followed by measured residual feedback.
        start, initial = self.measured()
        self.yaw_rad = yaw
        self.pitch_rad = pitch
        goal = Rotation.from_euler("ZY",[yaw,pitch]) * self.home_rotation if orientation is None else orientation
        rotation_delta = (initial.inv() * goal).as_rotvec()
        cfg = self.arm._config
        # Cubic easing bounds the increments and starts/stops the guarded
        # transfer smoothly. Keep the legacy interpolation for default calls.
        count = self.interpolation_steps(np.linalg.norm(target-start),np.linalg.norm(rotation_delta),speed,cfg.max_step_m)
        samples = []
        started = time.monotonic()
        def capture():
            actual, orientation = self.measured()
            err = float(np.linalg.norm(actual-target))
            angle = float((orientation.inv()*goal).magnitude())
            command_rotation = Rotation.from_matrix(self.command[:3,:3])
            command_tip = self.command[:3,3] + command_rotation.apply(self.offset)
            samples.append(dict(command_position_m=command_tip.tolist(),
                                command_orientation_xyzw=command_rotation.as_quat().tolist(),
                                step=self.arm.observation['step'], position_m=actual.tolist(),
                                orientation_xyzw=orientation.as_quat().tolist(),
                                joint_positions_rad=np.asarray(self.arm.observation.get('joints',[])).reshape(-1).tolist(),
                                translation_error_m=err, rotation_error_rad=angle))
            return actual, err, angle
        actual, err, angle = capture()
        for index in range(1, min(count,40)+1):
            fraction = index/count
            if speed < 1.:
                fraction = fraction*fraction*(3.-2.*fraction)
            self.step(start+(target-start)*fraction, initial*Rotation.from_rotvec(rotation_delta*fraction))
            actual, err, angle = capture()
        reason = 'step_limit'
        for _ in range(min(cfg.settle_steps, max(0,40-len(samples)+1))):
            # Do not hand a moving jaw to the next Operation at first entry into the
            # arrival sphere. Use the available settling cycles for fine positioning.
            if len(samples)>count+1 and err < .001 and angle < .01:
                break
            if len(samples) >= count+4 and abs(err-samples[-4]['translation_error_m']) < .002 and abs(angle-samples[-4]['rotation_error_rad']) < .01:
                reason = 'stalled'
                break
            self.step(target,goal)
            actual, err, angle = capture()
        reached = err < .005 and angle < .10
        self.settle_history.append(max(0,len(samples)-1-min(count,40)))
        result = dict(simulated=True, frame_id='base', position_m=actual.tolist(),
                      target_reached=reached, command_completed=True, command_may_have_been_sent=True,
                      target_position_m=target.tolist(), orientation_xyzw=samples[-1]['orientation_xyzw'],
                      translation_error_m=err, rotation_error_rad=angle,
                      steps_used=len(samples)-1, elapsed_s=time.monotonic()-started,
                      termination_reason='reached' if reached else reason)
        with (self.out/'tcp.jsonl').open('a') as log:
            print(json.dumps(dict(result=result,samples=samples,target_orientation_xyzw=goal.as_quat().tolist(),
                                  interpolated_steps=min(count,40),settle_steps=len(samples)-1-min(count,40))),file=log)
        return result

    def capture(self, kind):
        artifact = uuid.uuid4().hex
        directory = self.root / 'var/data' / kind / artifact
        directory.mkdir(mode=0o700, parents=True)
        return directory, artifact

    def snapshot(self, obs, camera):
        stamp = time.time()
        directory, artifact = self.capture('photos')
        img = Image.fromarray(obs['images'][camera])
        path = directory / 'frame.jpg'
        img.save(path, quality=95)
        depth = obs.get('depth', {}).get(camera)
        if depth is not None:
            np.savez_compressed(directory / 'rgbd.npz', depth_m=np.asarray(depth['depth_m'], dtype=np.float32),
                                intrinsics=depth['intrinsics'], base_from_camera=depth['base_from_camera'])
        metadata = directory / 'metadata.json'
        result = dict(simulated=True, image_available=True, artifact_id=artifact, image_path=str(path),
                      metadata_path=str(metadata), width=img.width, height=img.height, frame_id=camera,
                      topic=camera, acquired_at=stamp, requested_at=stamp, received_age_s=0., encoding='jpeg')
        proprio=dict(flange_pose_base=np.asarray(obs['eef_pose']).tolist(),
                    joint_positions_rad=np.asarray(obs.get('joints',[])).reshape(-1).tolist(),
                    initial_rotation=self.home_rotation.as_matrix().tolist(),flange_tip_offset=self.offset.tolist(),
                    commanded_yaw_rad=self.yaw_rad,commanded_pitch_rad=self.pitch_rad,
                    robot=obs.get('robot'),workspace_min_m=list(self.arm._config.workspace_min_m),
                    workspace_max_m=list(self.arm._config.workspace_max_m))
        proprio['control_cost']={'max_step_m':self.arm._config.max_step_m,
                    'settle_estimate':int(np.median(self.settle_history[-16:])) if self.settle_history else 2,
                    'remaining_steps':max(0,self.horizon-obs['step']) if self.horizon is not None else None}
        metadata.write_text(json.dumps({**result, 'step':obs['step'],'proprioception':proprio}))
        self.snapshots[artifact] = (obs['step'], camera, img.size)
        return result

    def cloud(self, obs, camera, frame):
        depth = obs['depth'][camera]
        z = depth['depth_m']
        v, u = np.nonzero(np.isfinite(z) & (z > 0))
        if not len(u):
            raise ValueError('Camera returned no valid depth')
        k = depth['intrinsics']
        dist = z[v,u]
        coords = np.column_stack(((u-k[0,2])*dist/k[0,0], (v-k[1,2])*dist/k[1,1], dist))
        if frame == 'base':
            t = depth['base_from_camera']
            coords = coords @ t[:3,:3].T + t[:3,3]
        image = obs['images'][camera]
        rgb = image[v*image.shape[0]//z.shape[0], u*image.shape[1]//z.shape[1]]
        array = np.empty(len(u), dtype=[('xyz','<f4',(3,)),('rgb','u1',(3,))])
        array['xyz'], array['rgb'] = coords, rgb
        directory, artifact = self.capture('point_clouds')
        path, meta = directory/'points.bin', directory/'metadata.json'
        array.tofile(path)
        result = dict(simulated=True, backend='ladder', artifact_id=artifact, points_path=str(path), metadata_path=str(meta),
                      format='xyzrgb_f32_u8_le', point_count=len(array), frame_id='base' if frame=='base' else camera,
                      acquired_at=time.time())
        meta.write_text(json.dumps({**result, 'step':obs['step']}))
        return result

    def call(self, name, args):
        obs = self.arm.observation
        camera = next(iter(obs['images']))
        tag = dict(backend='ladder', simulated=True)
        position = self.measured()[0].tolist()
        opening = float(np.clip(obs['gripper'],0,1))
        if name == 'status':
            budget={} if self.horizon is None else dict(control_horizon=self.horizon,remaining_steps=max(0,self.horizon-obs['step']))
            return dict(**tag, **budget,step=obs['step'], frame_id='base', position_m=position, opening=opening,
                        cameras=list(obs['images']), workspace_min_m=list(self.arm._config.workspace_min_m),
                        workspace_max_m=list(self.arm._config.workspace_max_m))
        if name == 'snapshot':
            return self.snapshot(obs, camera)
        if name == 'point_cloud':
            return self.cloud(obs, camera, args['frame'])
        if name == 'arm_pose':
            quat = Rotation.from_matrix(obs['eef_pose'][:3,:3]).as_quat().tolist()
            return dict(**tag, frame_id='base', position_m=position, orientation_xyzw=quat)
        if name == 'pixel_to_base':
            record = self.snapshots.get(args['artifact_id'])
            if not record or record[0] != obs['step']:
                raise ValueError('Snapshot is missing or stale; capture a current frame')
            _, camera, (width, height) = record
            x, y = args['x'], args['y']
            if not (0 <= x < width and 0 <= y < height):
                raise ValueError('Pixel outside camera image')
            xyz = self.arm.locate(camera, x, y)
            if xyz is None:
                raise ValueError('No depth at pixel')
            return dict(simulated=True, frame_id='base', position_m=xyz.tolist())
        if name == 'gripper_state':
            return dict(**tag, opening=opening, acquired_at=time.time())
        if name == 'set_gripper':
            if args.get('expected_pulses') is not None:
                raise ValueError('This device reports normalized opening, not pulse feedback')
            target = float(args['opening'])
            self.gripper_command = target
            travel = [opening]
            stable = False
            minimum = int(args.get('settle_steps',0))
            # Complete at most one additional stability window when closure is still settling.
            limit=max(self.arm._config.gripper_steps,minimum)
            for _ in range(limit + (4 if target == 0 else 0)):
                self.arm.step(self.command, target)
                travel.append(float(np.clip(self.arm.observation['gripper'],0,1)))
                stable = len(travel)>3 and max(travel[-4:])-min(travel[-4:])<.005
                if stable and len(travel)-1 >= minimum:
                    break
            actual = travel[-1]
            with (self.out/'aperture.jsonl').open('a') as log:
                print(json.dumps(dict(target=target,measured=travel,stable=stable,
                                      end_step=self.arm.observation['step'])),file=log)
            return dict(**tag, opening=actual, acquired_at=time.time(), command_completed=True,
                        target_opening=target, stable=stable, steps_used=len(travel)-1,
                        target_reached=abs(target-actual)<0.05)
        if name == 'move_tip':
            target = np.asarray(args['position_m'])
            if not (np.isfinite(target).all() and (target>=self.arm._config.workspace_min_m).all()
                    and (target<=self.arm._config.workspace_max_m).all()):
                raise ValueError('Target outside configured arm workspace')
            orientation = None
            if 'orientation_xyzw' in args:
                q = np.asarray(args['orientation_xyzw'],dtype=float)
                if q.shape!=(4,) or not np.isfinite(q).all() or abs(np.linalg.norm(q)-1.)>1e-4 or any(k in args for k in ('yaw_rad','pitch_rad')):
                    raise ValueError('Expected a unit base-frame flange quaternion without yaw/pitch')
                orientation=Rotation.from_quat(q)
            return self.drive(target,float(args.get('yaw_rad',self.yaw_rad)),float(args.get('pitch_rad',self.pitch_rad)),orientation,float(args.get('speed_scale',1.)))
        raise ValueError('Unknown device operation')


class LadderHardware:
    def run(self, arm):
        root = Path(os.environ['ULTRON_NATIVE_RUNTIME'])
        out = Path(os.environ['ULTRON_NATIVE_RUN'])
        device = Device(arm, out, root)
        path = root/'var/run/ladder-device.sock'
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(path))
            try:
                path.chmod(0o600)
                listener.listen(4)
                listener.settimeout(.4)
                (out/'instruction.txt').write_text(arm.task, encoding='utf-8')
                (out/'ready').touch()
                while not (out/'finish').exists():
                    try:
                        client, _ = listener.accept()
                    except socket.timeout:
                        continue
                    with client:
                        client.settimeout(4)
                        with client.makefile('rb') as stream:
                            item = stream.readline(16384)
                        request=json.loads(item)
                        name,args=request[:2]
                        owner=request[2] if len(request)==3 else {}
                        ticket=None
                        if name in ('move_tip','set_gripper') and all(isinstance(owner.get(k),str) and len(owner[k])==32 and
                                all(ch in '0123456789abcdef' for ch in owner[k]) for k in ('source','operation_id')):
                            ticket=root/'var/data'/'terminal-camera.json'
                            value=dict(acb=owner['source'],operation=owner['operation_id'],episode=out.name,
                                       before=arm.observation['step'],issued_at=time.time())
                            temp=ticket.with_suffix('.tmp');temp.write_text(json.dumps(value));os.replace(temp,ticket)
                        before = arm.observation['step']
                        try:
                            reply = {'result':device.call(name,args)}
                        except (ValueError, KeyError, OSError) as exc:
                            reply = {'error':str(exc)}
                        with (out/'device.jsonl').open('a') as log:
                            print(json.dumps(dict(op=name, args=args, before=before, after=arm.observation['step'], **reply)),file=log)
                        try:
                            client.sendall((json.dumps(reply,allow_nan=False)+'\n').encode())
                        except (BrokenPipeError, ConnectionResetError):
                            pass
            finally:
                path.unlink(missing_ok=True)
