"""Per-interface resource contracts. Synthetic adapters only; no real ROS or motion."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from agentic.config import Config,initialize
from agentic.adapters.robot_mock import MockRobot
from agentic.kernel.catalog import Catalog,builtin
from agentic.kernel.requests import ResourceClaim as Claim,ResourceUsage
from agentic.kernel.resources import Resources
from agentic.kernel.runtime import Kernel
from agentic.kernel.scheduler import Scheduler
from agentic.kernel.services.robot import RobotService
from agentic.kernel.services.robot_resources import RobotResources
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError

def claim_map(usage):return {c.name:(c.mode,c.units) for c in usage.resources}

async def until(predicate):
    async def poll():
        while not predicate():await asyncio.sleep(.005)
    await asyncio.wait_for(poll(),3)

class PolicyTests(unittest.TestCase):
    def setUp(self):self.policy=RobotResources()

    def test_every_robot_sdk_has_a_complete_envelope(self):
        for name,contract in CONTRACTS.items():
            if name.startswith('robot.'):
                envelope=self.policy.envelope(name.split('.')[1])
                self.assertEqual(len(envelope.resources),len({c.name for c in envelope.resources}))

    def test_fk_is_not_a_device_state_reader(self):
        self.assertEqual(claim_map(self.policy.usage('forward_kinematics',{})),{'ros.kinematics':('capacity',1)})
        self.assertFalse(RobotResources(True).usage('forward_kinematics',{}).resources)

    def test_feedback_is_shared_state_but_serialized_ros_bus(self):
        for method in ('get_joint_state','gripper_state'):
            self.assertEqual(claim_map(self.policy.usage(method,{})),{
                'robot.arm':('shared',1),'robot.gripper':('shared',1),'ros.servo_bus':('capacity',1)})

    def test_sensor_cloud_does_not_take_fk_but_base_cloud_does(self):
        sensor=claim_map(self.policy.usage('point_cloud',{'frame':'sensor'}))
        base=claim_map(self.policy.usage('point_cloud',{'frame':'base'}))
        self.assertNotIn('ros.kinematics',sensor);self.assertIn('ros.kinematics',base)
        self.assertIn('ros.servo_bus',sensor)
        self.assertTrue(all(mode=='shared' for name,(mode,_) in sensor.items() if name.startswith('robot.')))

    def test_identity_transform_is_pure_but_live_transform_keeps_state_stable(self):
        self.assertEqual(self.policy.usage('transform_points',{'source_frame':'base','target_frame':'base'}).resources,())
        self.assertEqual(set(claim_map(self.policy.usage('transform_points',{'source_frame':'camera','target_frame':'base'}))),
                         {'robot.arm','robot.gripper','robot.base','ros.tf'})

    def test_gripper_command_needs_arm_stability_but_does_not_write_arm_or_use_fk(self):
        usage=self.policy.usage('set_gripper',{'opening':1})
        demand=claim_map(usage)
        self.assertEqual(demand['robot.arm'],('shared',1));self.assertEqual(demand['robot.gripper'],('exclusive',1))
        self.assertNotIn('robot.camera',demand);self.assertNotIn('ros.kinematics',demand)
        self.assertEqual(usage.uncertain,('robot.gripper',))

    def test_joint_targets_and_offsets_resolve_by_affected_actuator(self):
        for method,params,changed in (
            ('set_joint_pulses',{'pulses':{'1':500}},('robot.arm',)),
            ('set_joint_pulses',{'pulses':{'10':500}},('robot.gripper',)),
            ('set_joint_pulses',{'pulses':{'1':500,'10':500}},('robot.arm','robot.gripper')),
            ('offset_joint_pulses',{'joint_id':10},('robot.gripper',)),
            ('offset_joint_pulses',{'joint_id':2},('robot.arm',))):
            with self.subTest(method=method,params=params):
                usage=self.policy.usage(method,params);demand=claim_map(usage)
                self.assertEqual(usage.uncertain,changed)
                self.assertEqual(demand['robot.arm'][0],'exclusive' if 'robot.arm' in changed else 'shared')
                self.assertEqual(demand['robot.gripper'][0],'exclusive' if 'robot.gripper' in changed else 'shared')
                self.assertEqual('ros.kinematics' in demand,'robot.arm' in changed)

    def test_execute_plan_preserves_gripper_and_does_not_recompute_fk(self):
        usage=self.policy.usage('execute_arm_plan',{})
        self.assertEqual(usage.uncertain,('robot.arm',));self.assertNotIn('ros.kinematics',claim_map(usage))
        self.assertEqual(claim_map(usage)['robot.gripper'],('shared',1))

    def test_device_and_backend_channel_capacity_cannot_be_inflated(self):
        for name in ('robot.arm','mock.base','ros.servo_bus','ros.kinematics'):
            with self.assertRaises(AgenticError):Resources(capacities={name:2})

    def test_resolver_cannot_request_an_undeclared_resource(self):
        async def forbidden(**params):raise AssertionError('must not dispatch')
        cap=builtin('robot.set_gripper',(Claim('robot.gripper'),),forbidden,
                    resource_resolver=lambda params:ResourceUsage((Claim('robot.arm'),)))
        with self.assertRaises(AgenticError):cap.usage({'opening':1})

class AdmissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_camera_and_feedback_overlap_but_readers_cannot_overlap_motion(self):
        policy=RobotResources();resources=Resources()
        async with resources.acquire(policy.usage('snapshot',{}).resources,owner='camera',queue='perception',kind='artifact'):
            async with resources.acquire(policy.usage('get_joint_state',{}).resources,owner='feedback',queue='manipulation',kind='query'):
                self.assertEqual(resources.held['robot.arm'],2)
            async def command():
                async with resources.acquire(policy.usage('set_gripper',{}).resources,owner='command',queue='manipulation',kind='command'):pass
            job=asyncio.create_task(command());await until(lambda:bool(resources.waiters))
            self.assertIn('robot.gripper',resources.snapshot()['waiting'][0]['blocked_resources'])
            job.cancel();await asyncio.gather(job,return_exceptions=True)

    async def test_two_ros_feedback_calls_remain_serialized(self):
        policy=RobotResources();resources=Resources()
        async with resources.acquire(policy.usage('get_joint_state',{}).resources,owner='first'):
            async def second():
                async with resources.acquire(policy.usage('gripper_state',{}).resources,owner='second'):pass
            job=asyncio.create_task(second());await until(lambda:bool(resources.waiters))
            self.assertEqual(resources.snapshot()['waiting'][0]['blocked_resources'],['ros.servo_bus'])
            job.cancel();await asyncio.gather(job,return_exceptions=True)

    async def test_inherited_camera_phase_still_blocks_outside_readers_and_releases_cleanly(self):
        policy=RobotResources(True);resources=Resources()
        devices=['mock.arm','mock.gripper','mock.camera','mock.base']
        async with resources.acquire([Claim(name) for name in devices],owner='phase'):
            resources.scopes['phase']=frozenset(devices)
            async def external():
                async with resources.acquire(policy.usage('snapshot',{}).resources,owner='external',queue='perception',kind='artifact'):pass
            outside=asyncio.create_task(external());await until(lambda:bool(resources.waiters))
            async with resources.acquire(policy.usage('snapshot',{}).resources,owner='child',scope='phase',queue='perception',kind='artifact'):pass
            resources.scopes.pop('phase')
        await outside;self.assertFalse(resources.held);self.assertFalse(resources.waiters)

class Controlled(MockRobot):
    """A fake backend can describe real-mode claims without importing ROS."""
    def __init__(self):super().__init__();self.started=asyncio.Event();self.release=asyncio.Event()
    def approval(self,params):return {'summary':'synthetic test'}
    def control_approval(self,name,params):return {'summary':'synthetic test'}
    async def set_gripper(self,**params):
        self.started.set();await self.release.wait();raise RuntimeError('synthetic uncertain command')
    async def forward_kinematics(self,**params):return {**await super().forward_kinematics(**params),'simulated':False}

class SchedulerTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_target_claims_are_frozen_and_failure_quarantines_only_written_device(self):
        control=Controlled();catalog=Catalog();RobotService(control).register(catalog)
        scheduler=Scheduler(catalog,allow_motion=True,require_motion_confirmation=False)
        key=scheduler.submit('a','robot.set_gripper',{'opening':1});await control.started.wait()
        row=scheduler.get('a',key)
        self.assertEqual(row['uncertain_resources'],['robot.gripper'])
        self.assertNotIn('ros.kinematics',{c['name'] for c in row['resource_claims']})
        control.release.set();await scheduler.jobs[key]
        self.assertEqual(set(scheduler.resources.quarantined),{'robot.gripper'})
        # Pure explicit-input FK stays usable despite an unrelated physical fault.
        fk=scheduler.submit('b','robot.forward_kinematics',{'pulses':{str(i):500 for i in range(1,6)}})
        await scheduler.jobs[fk];self.assertEqual(scheduler.get('b',fk)['state'],'succeeded')
        self.assertFalse(scheduler.resources.held)

    async def test_scheduler_rejects_resource_policy_escape_before_any_operation_or_effect(self):
        async def forbidden(**params):raise AssertionError('must not dispatch')
        catalog=Catalog();catalog.register(builtin('robot.set_gripper',(Claim('robot.gripper'),),forbidden,
            resource_resolver=lambda params:ResourceUsage((Claim('robot.arm'),))))
        scheduler=Scheduler(catalog,allow_motion=True,require_motion_confirmation=False)
        with self.assertRaises(AgenticError):scheduler.submit('a','robot.set_gripper',{'opening':1})
        self.assertFalse(scheduler.operations);self.assertFalse(scheduler.jobs)

    async def test_mock_scheduler_feedback_completes_while_snapshot_is_still_running(self):
        started=asyncio.Event();release=asyncio.Event();robot=MockRobot()
        async def snapshot():started.set();await release.wait();return await MockRobot.snapshot(robot)
        robot.snapshot=snapshot
        catalog=Catalog();RobotService(robot,simulated=True).register(catalog);scheduler=Scheduler(catalog)
        photo=scheduler.submit('a','robot.snapshot',{});await started.wait()
        query=scheduler.submit('b','robot.get_joint_state',{});await asyncio.wait_for(scheduler.jobs[query],1)
        self.assertEqual(scheduler.operations[query].state,'succeeded');self.assertFalse(scheduler.jobs[photo].done())
        release.set();await scheduler.jobs[photo];self.assertFalse(scheduler.resources.held)

    async def test_model_cancel_before_first_turn_has_one_terminal_audit_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root=initialize(Path(directory));kernel=Kernel(Config(root))
            key=kernel.models.start([{'role':'user','content':'must never be sent'}],'test')['id']
            kernel.models.cancel(key)
            await asyncio.gather(kernel.models.requests[key]['job'],return_exceptions=True);await asyncio.sleep(0)
            row=kernel.models.get(key)
            self.assertEqual(row['state'],'cancelled');self.assertIsNotNone(row['finished_at'])
            self.assertGreaterEqual(row['cancellation_s'],0);self.assertIsNone(row['started_at'])
            records=[json.loads(line) for line in (root/'var/log/models.jsonl').read_text().splitlines()]
            self.assertEqual(len(records),1);self.assertNotIn('must never be sent',json.dumps(records))
            await kernel.stop()


class ReadOnlyBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_identity_transform_does_not_start_a_ros_worker(self):
        from types import SimpleNamespace
        from agentic.adapters.ros.robot import RobotBackend
        class Backend:
            config=SimpleNamespace(ros={})
            def run(self,*args):raise AssertionError("ROS worker must not start")
        points=[[1.,2.,3.]]
        result=await RobotBackend(Backend()).transform_points(points,"same","same")
        self.assertEqual(result['points_m'],points)
        self.assertIsNot(result['points_m'],points)

class FeedbackDiagnosticsTests(unittest.TestCase):
    def worker(self,states):
        from types import SimpleNamespace
        from agentic.adapters.ros.robot_worker import Worker
        worker=Worker.__new__(Worker);worker.payload={'state_service':'test'}
        worker.call=lambda *args:SimpleNamespace(state=[SimpleNamespace(position=p) for p in states])
        return worker
    def modules(self):
        import types
        parent=types.ModuleType('ros_robot_controller_msgs');parent.__path__=[]
        msg=types.ModuleType('ros_robot_controller_msgs.msg')
        msg.GetBusServoCmd=lambda **args:types.SimpleNamespace(**args)
        srv=types.ModuleType('ros_robot_controller_msgs.srv')
        srv.GetBusServoState=types.SimpleNamespace(Request=types.SimpleNamespace)
        return {'ros_robot_controller_msgs':parent,'ros_robot_controller_msgs.msg':msg,'ros_robot_controller_msgs.srv':srv}
    def test_incomplete_positions_report_specific_joint_without_retry(self):
        from unittest.mock import patch
        from agentic.adapters.ros.robot_worker import Failure
        with patch.dict('sys.modules',self.modules()):
            with self.assertRaises(Failure) as raised:self.worker([[500],[725],[],[149],[500],[501]]).pulses()
        self.assertEqual(raised.exception.details['invalid_joint_ids'],[3])
        self.assertEqual(raised.exception.details['returned_position_counts']['3'],0)
    def test_truncated_response_is_not_assigned_to_the_wrong_joint(self):
        from unittest.mock import patch
        from agentic.adapters.ros.robot_worker import Failure
        with patch.dict('sys.modules',self.modules()):
            with self.assertRaises(Failure) as raised:self.worker([[500]]).pulses()
        self.assertEqual(raised.exception.details,{'expected_state_count':6,'returned_state_count':1})
