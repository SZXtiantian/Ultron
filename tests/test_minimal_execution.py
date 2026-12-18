import unittest
from types import SimpleNamespace as NS

from agentic.execution.harness.autonomous import remaining_order, same_start, retry_unplanned
from agentic.kernel.services.world_state import WorldState
from agentic.sdk.errors import AgenticError


class MinimalExecution(unittest.IsolatedAsyncioTestCase):
    def test_filter_plan(self):
        self.assertEqual(remaining_order(['a','b','c'],['b','c'],['c']),['c','b'])
        self.assertIsNone(remaining_order(['b'],['b','d'],['d']))

    def test_repeated_suffix(self):
        old=dict(grip='g',start='1',position=[1,2,3],orientation=[0,0,0,1])
        robot=dict(operation_id='2',tcp_position_m=old['position'],tcp_orientation_xyzw=old['orientation'])
        self.assertTrue(same_start(old,'g',robot))
        robot['tcp_position_m']=[2,2,3]
        self.assertFalse(same_start(old,'g',robot))
        self.assertFalse(same_start(old,'next',robot))

    def test_revisit_not_double_counted(self):
        row=dict(deferred=['b'],deferred_plans=dict(b=dict(retried=False)),
                 grasp_recovery=dict(attempts={},blocked={},return_visits={'b':{}}))
        self.assertIsNone(retry_unplanned(row,['b'],21))

    def setUp(self):
        w=self.w=WorldState.__new__(WorldState)
        self.point=dict(position_m=[0,0,.03],orientation_xyzw=[0,0,0,1])
        self.route=dict(plate_destination=True,place_on_support=True,release=self.point,
                        retreat=dict(position_m=[0,0,.06]),destination_id='plate')
        self.rel=dict(subject='object',owner_acb='a',source_handle='source',grip_operation_id='g')
        self.op=NS(task_id='a',id='open')
        self.move=dict(id='m',task_id='a',state='succeeded',kind='command',started_at=1,
                       capability='robot.move_tip',result=dict(self.point,command_completed=True,
                       frame_id='base',target_reached=True,target_position_m=self.point['position_m']))
        w.kernel=NS(config=NS(robot={'backend':'ladder'}),acbs=NS(agent=NS(history=lambda key:[self.move])))
        w.robot=dict(operation_id='m',artifact_id='now',step=4,tcp_position_m=self.point['position_m'],
                     tcp_orientation_xyzw=self.point['orientation_xyzw'])
        w.minimal_ladder=True
        w.minimal_owner='a'
        w._active_route=lambda *args:self.route
        w.measurement=lambda key:dict(resource_handle='plate',instance_id='p')
        w._owns_frame=lambda *args:True
        w.resource=lambda *args:None
        w.resources={'source':NS(instance='i',artifact='frame')}
        w.missed_plate_transport=lambda *args:None
        w.commit=lambda step,changes,op:self.rel.update(changes[0][2])

    async def test_bound_landing(self):
        w=self.w
        await w.check_plate_open(self.op,self.rel)
        self.assertEqual(self.rel['plate_open']['plate_check']['basis'],'measured_set_down')
        def allowed(op):
            return w.permits_segment(self.rel,{},release=True,operation=op)
        self.assertTrue(allowed('open'))
        self.assertFalse(allowed('different'))
        w.robot['artifact_id']='other'
        self.assertFalse(allowed('open'))

    async def test_no_landing(self):
        self.move['result']['target_reached']=False
        with self.assertRaises(AgenticError):
            await self.w.check_plate_open(self.op,self.rel)

    def test_isolation(self):
        w=self.w
        self.assertFalse(w.minimal_trial('other'))
        w.kernel.config.robot['backend']='hardware'
        self.assertFalse(w.minimal_trial('a'))
        w.kernel.config.robot['backend']='ladder'
        del w.minimal_ladder
        self.assertFalse(w.minimal_trial('a'))
