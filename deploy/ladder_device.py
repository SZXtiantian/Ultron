"""LADDER plugin exposing only sensor readings and Cartesian actuator commands on a local socket."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import sys
import socket
import time
import uuid

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation


def reference_controller(arm, observe, issue):
    """Bind the official GPT-Policy SimRobot to this admitted LADDER device."""
    files = Path(os.environ['ULTRON_LADDER_GPT_RUNFILES'])
    sys.path.insert(0, str(files / '+_repo_rules+gpt_policy_repo/src'))
    spec = importlib.util.spec_from_file_location(
        '_ladder_host', files / '_main/ladder/components/inference/models/gpt_policy/host.py')
    host = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = host
    spec.loader.exec_module(host)

    class Controller(host.SimRobot):
        speed = 1.
        def _sample_count(self, start, target):
            # Scale only explicit SDK limits. The default is the unmodified host.
            if self.speed == 1.:
                self.count = super()._sample_count(start, target)
            else:
                limits = SimpleNamespace(
                    max_translation_per_step_m=self.config.max_translation_per_step_m*self.speed,
                    max_rotation_per_step_rad=self.config.max_rotation_per_step_rad*self.speed)
                self.count = host.SimRobot._sample_count(SimpleNamespace(config=limits),start,target)
            return self.count

    config = host.HostConfig(tool_offset_m=arm._config.tool_offset_m, control_hz=5.,
        max_translation_per_step_m=arm._config.max_step_m, max_rotation_per_step_rad=.2,
        settle_steps=arm._config.settle_steps, gripper_steps=arm._config.gripper_steps,
        max_steps_per_segment=40)
    return Controller(config, observe, issue)


class Device:
    def __init__(self, arm, out, root):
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
        self.on_step = None
        self.host = reference_controller(arm,self._observe,self._act)
        self.active_operation=None
        self.last_move=None
        self.active_owner=None
        self.published=None
        self.world=None
        if (root/'var/run/world-state-enabled').is_file():
            self.world=root/'var/data/world_state'/out.name
            (self.world/'frames').mkdir(mode=0o700,parents=True)
            self.publish_observation(arm.observation)

    @staticmethod
    def publish_index(path,record):
        tmp=path.with_suffix('.tmp')
        tmp.write_text(json.dumps(record,allow_nan=False))
        os.replace(tmp,path)

    def publish_observation(self,obs):
        if self.world is None:return
        step=int(obs['step'])
        if self.published and self.published[0]==step:return
        camera=next(iter(obs['images']))
        frame=self.snapshot(obs,camera)
        position,rotation=self.measured()
        index=dict(episode_id=self.out.name,step=step,camera_id=camera,artifact_id=frame['artifact_id'],
            timestamp=frame['acquired_at'],operation_id=self.active_operation,
            tcp_position_m=position.tolist(),tcp_orientation_xyzw=rotation.as_quat().tolist(),
            joint_positions_rad=np.asarray(obs.get('joints',[])).reshape(-1).tolist(),
            gripper_opening=float(obs['gripper']),robot_id=obs.get('robot') or 'ladder')
        self.publish_index(self.world/'frames'/f'{step:06d}.json',index)
        self.publish_index(self.world.parent/'current.json',dict(episode_id=self.out.name,step=step))
        self.published=(step,frame)

    def _observe(self):
        obs=self.arm.observation
        return SimpleNamespace(state=SimpleNamespace(eef_pose=obs['eef_pose'],
            joints=obs.get('joints'),gripper_state=[obs['gripper']]))

    def _act(self, action):
        self.last_move=None
        self.command = action.arm_action.to_homogeneous_matrix()
        try:
            self.arm.step(self.command,action.gripper_action)
        except BaseException as exc:
            if self.world is not None:
                # The official ProgramEpisode raises this only on its terminal state.
                # Socket errors and a missing camera exposure alone are not terminal signals.
                program=sys.modules.get('ladder.components.inference.api.client.program')
                if program and isinstance(exc,program.EpisodeOver):
                    self.publish_index(self.world/'ended.json',dict(episode_id=self.out.name,
                        operation_id=self.active_operation,event='EpisodeOver',timestamp=time.time()))
                if self.arm.observation and self.arm.observation['step']>self.published[0]:
                    self.publish_observation(self.arm.observation)
                else:
                    self.publish_index(self.world/'missing.json',dict(after_step=self.published[0],
                        operation_id=self.active_operation,reason='step_ended_without_new_observation'))
            raise
        self.publish_observation(self.arm.observation)
        if self.on_step is not None:
            self.on_step()

    def measured(self):
        flange = np.asarray(self.arm.observation['eef_pose'], dtype=float)
        rotation = Rotation.from_matrix(flange[:3,:3])
        return flange[:3,3] + rotation.apply(self.offset), rotation

    def drive(self, target, yaw, pitch=0., orientation=None, speed=1., reuse_only=None):
        goal = Rotation.from_euler("ZY",[yaw,pitch]) * self.home_rotation if orientation is None else orientation
        last=self.last_move
        step=self.arm.observation['step']
        if (last and last['owner']==self.active_owner and last['step']==step
                and (not reuse_only or reuse_only==last['operation_id'])
                and np.array_equal(target,last['target'])
                and (last['goal'].inv()*goal).magnitude()<1e-12):
            actual,rotation=self.measured()
            err=float(np.linalg.norm(actual-target))
            angle=float((rotation.inv()*goal).magnitude())
            if err<.005 and angle<.10:
                return dict(simulated=True,frame_id='base',position_m=actual.tolist(),
                    orientation_xyzw=rotation.as_quat().tolist(),target_position_m=target.tolist(),
                    target_reached=True,translation_error_m=err,rotation_error_rad=angle,
                    command_completed=False,command_may_have_been_sent=False,steps_used=0,
                    reused=True,source_operation_id=last['operation_id'],step=step,
                    termination_reason='no_op_already_reached')
        self.last_move=None
        if reuse_only:raise ValueError('Prior waypoint cannot be reused without motion')
        self.yaw_rad = yaw
        self.pitch_rad = pitch
        # SDK translation is already the finger TCP, but orientation is the flange.
        # SimRobot._issue converts the tool rotation and TCP back to flange once.
        tcp = np.eye(4)
        tcp[:3,3] = target
        tcp[:3,:3] = goal.as_matrix() @ self.host._flange_to_tool
        self.host.speed = speed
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
        capture()
        self.on_step = capture
        try:
            used = self.host._drive_to(tcp,self.host.config.settle_steps,self.host.config.max_steps_per_segment)
        finally:
            self.on_step = None
        count = self.host.count
        err,angle = samples[-1]['translation_error_m'],samples[-1]['rotation_error_rad']
        actual = np.asarray(samples[-1]['position_m'])
        reason = 'step_limit' if used >= self.host.config.max_steps_per_segment else 'settle_ended'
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
        if reached and result['steps_used'] and self.active_operation and self.active_owner:
            self.last_move=dict(target=target.copy(),goal=goal,step=self.arm.observation['step'],
                                owner=self.active_owner,operation_id=self.active_operation)
        return result

    def capture(self, kind):
        artifact = uuid.uuid4().hex
        directory = self.root / 'var/data' / kind / artifact
        directory.mkdir(mode=0o700, parents=True)
        return directory, artifact

    def snapshot(self, obs, camera):
        if self.published and self.published[0]==obs['step'] and self.published[1]['frame_id']==camera:
            return self.published[1].copy()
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
        metadata.write_text(json.dumps({**result, 'step':obs['step'],'proprioception':proprio,
                                        'episode_id':self.out.name,'operation_id':self.active_operation}))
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
            self.last_move=None
            if args.get('expected_pulses') is not None:
                raise ValueError('This device reports normalized opening, not pulse feedback')
            target = float(args['opening'])
            travel = [opening]
            minimum = int(args.get('settle_steps',0))
            self.on_step = lambda: travel.append(self.host._openness())
            def settled():
                return len(travel)>3 and max(travel[-4:])-min(travel[-4:])<.005
            try:
                self.host._set_gripper(dict(gripper=target))
                # Preserve the SDK minimum and the stricter observed stability window
                # within the same physical limit, including the official command.
                while (len(travel)-1 < self.host.config.gripper_steps and
                       (len(travel)-1 < minimum or not settled())):
                    self.host._issue(self.host._commanded if self.host._commanded is not None
                                     else self.host.tcp_pose())
            finally:
                self.on_step = None
            stable = settled() and len(travel)-1 >= minimum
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
            return self.drive(target,float(args.get('yaw_rad',self.yaw_rad)),float(args.get('pitch_rad',self.pitch_rad)),orientation,float(args.get('speed_scale',1.)),args.get('_reuse_only'))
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
                        device.active_operation=owner.get('operation_id')
                        device.active_owner=owner.get('source')
                        try:
                            reply = {'result':device.call(name,args)}
                        except (ValueError, KeyError, OSError) as exc:
                            if name in ('move_tip','set_gripper'):device.last_move=None
                            reply = {'error':str(exc)}
                        finally:
                            device.active_operation=None
                            device.active_owner=None
                        with (out/'device.jsonl').open('a') as log:
                            print(json.dumps(dict(op=name, args=args, before=before, after=arm.observation['step'], **reply)),file=log)
                        try:
                            client.sendall((json.dumps(reply,allow_nan=False)+'\n').encode())
                        except (BrokenPipeError, ConnectionResetError):
                            device.last_move=None
            finally:
                path.unlink(missing_ok=True)
