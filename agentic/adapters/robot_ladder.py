"""Kernel-side binding to the local LADDER simulator. No task policy lives here."""
import asyncio
import json

from agentic.kernel.catalog import builtin
from agentic.kernel.services.robot_resources import RobotResources
from agentic.sdk.errors import AgenticError


def episode_end(root):
    """Trust only this adapter's terminal event for the ticketed operation in the active scene."""
    data=root/'var/data'
    world=data/'world_state'
    if not (world/'current.json').is_file():return None
    episode=json.loads((world/'current.json').read_bytes())['episode_id']
    if not episode or '/' in episode or episode in ('.','..'):return None
    marker=world/episode/'ended.json'
    ticket=data/'terminal-camera.json'
    if not marker.is_file() or not ticket.is_file():return None
    end=json.loads(marker.read_bytes())
    active=json.loads(ticket.read_bytes())
    if (end.get('event')=='EpisodeOver' and episode==end.get('episode_id')==active.get('episode')
            and end.get('operation_id') and end['operation_id']==active.get('operation')
            and end['timestamp']>=active['issued_at']):
        return dict(**end,acb=active['acb'])


class LadderRobot:
    def __init__(self, config):
        self.root = config.root
        self.path = config.root / 'var/run/ladder-device.sock'

    async def invoke(self, method, params):
        if episode_end(self.root):
            raise AgenticError('episode_ended','No device calls after terminal event',
                               {'command_may_have_been_sent':False})
        try:
            reader, writer = await asyncio.open_unix_connection(str(self.path))
        except OSError as exc:
            raise AgenticError('device_offline', 'LADDER device is not connected') from exc
        try:
            from agentic.kernel.identity import identity
            ctx=identity.get() or {}
            ticket={k:ctx.get(k) for k in ('source','operation_id')}
            writer.write((json.dumps([method,params,ticket],allow_nan=False)+'\n').encode())
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), timeout=25)
            if not raw:
                event=episode_end(self.root)
                if event:
                    raise AgenticError('episode_ended','Simulator terminated before acknowledgement',
                                       {'command_may_have_been_sent':True,'operation_id':event['operation_id']})
                raise AgenticError('device_offline','Device disconnected before acknowledgement')
            reply = json.loads(raw)
            if 'error' in reply:
                raise AgenticError('device_error', reply['error'])
            return reply['result']
        finally:
            writer.close()
            await writer.wait_closed()

    def register(self, catalog):
        resources = RobotResources(simulated=True)
        methods = (
            ('status', 'arm_pose', 'Read LADDER camera names, workspace limits, fingertip position and gripper opening.'),
            ('snapshot', 'snapshot', 'Capture the current LADDER RGB camera image. Returns a JPEG path, an artifact ID and image dimensions.'),
            ('point_cloud', 'point_cloud', 'Capture the current LADDER RGB-D point cloud in sensor or base coordinates. Returns an XYZRGB file.'),
            ('arm_pose', 'arm_pose', 'Read current LADDER fingertip position in base-frame metres and wrist orientation as an XYZW quaternion.'),
            ('gripper_state', 'gripper_state', 'Read measured LADDER gripper opening from 0 (closed) to 1 (open).'),
            ('set_gripper', 'set_gripper', 'Command a normalized LADDER gripper opening. Returns measured opening and whether the target was reached.'),
            ('move_tip', 'execute_arm_plan', 'Move the LADDER fingertip to absolute base-frame XYZ in metres with optional base-Z yaw_rad and yaw-relative pitch_rad in radians, composed with initial wrist. Alternatively pass the full base-frame flange orientation_xyzw returned by grasp.plan. speed_scale controls interpolation. Read translation_error_m, rotation_error_rad and target_reached.'),
            ('pixel_to_base', 'snapshot', 'Unproject an (x, y) pixel of a current LADDER snapshot using its registered depth. Returns base-frame XYZ in metres.'),
        )
        for method, profile, description in methods:
            async def dispatch(_method=method, **params):
                return await self.invoke(_method, params)
            from dataclasses import replace
            cap=builtin('robot.'+method,resources.envelope(profile).resources,dispatch,simulated=True,description=description)
            if method in ('move_tip','set_gripper'):
                contract=dict(device='ladder',role='cartesian' if method=='move_tip' else 'aperture',
                              inspection_axis=2,inspection_bounds='device_workspace',visual_retention_requires_inspection=True,
                              position_resolution_m=.005,
                              retention='After closure one same-axis inspection lift is available. Transfer requires a fresh evidence.verify(effect="payload_held", target=..., artifact_id=...) result.')
                cap=replace(cap,metadata={'physical_contract':contract})
            catalog.register(cap)
