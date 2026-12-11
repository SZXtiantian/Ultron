import copy
import json
from pathlib import Path
import tempfile
import unittest

from agentic.execution.acb.contracts import arguments
from agentic.execution.acb.client import parent_report
from agentic.execution.acb.scene import assess_checks
from agentic.execution.acb.store import ControlStore
from agentic.execution.planner import parent_policy
from agentic.sdk.errors import AgenticError


class NativeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.before={'photo':{'artifact_id':'before'},'pose':{'frame_id':'base','position_m':[.3,0,.12]}}
        self.after={'photo':{'artifact_id':'after'},'pose':{'frame_id':'base','position_m':[.3,0,.13994]}}
        self.report={'ok':True,'operations':[{'capability':'robot.snapshot','state':'succeeded',
                                              'result':{'image_available':True,'artifact_id':'worker-photo'}},
                                            {'capability':'robot.move_tip','state':'succeeded',
                                             'result':{'position_m':[.3,0,.13994]}}]}
        self.checks=[{'kind':'photo'},{'kind':'translation','delta_m':[0,0,.02]}]

    def assess(self, checks=None, verdict=None):
        return assess_checks(self.checks if checks is None else checks,self.before,self.after,self.report,verdict)

    def test_reads_measured_displacement_and_requires_camera_operation(self):
        self.assertEqual(self.assess(),'met')
        self.report['result']={'moved_up_2cm_measured':True}
        self.after['pose']['position_m'][2]=.12
        self.report['operations'][1]['result']['position_m'][2]=.12
        self.assertEqual(self.assess(),'not_met')
        self.after['pose']['position_m'][2]=.14
        self.report['operations']=[]
        self.assertEqual(self.assess(),'not_met')

    def test_stale_frame_unavailable_reading_or_wrong_frame_cannot_pass(self):
        self.after['photo']['artifact_id']='before'
        self.assertEqual(self.assess(),'unknown')
        self.after['photo']['artifact_id']='new'
        self.after['pose']['frame_id']='sensor'
        self.assertEqual(self.assess(),'unknown')
        self.report['ok']=False
        self.assertEqual(self.assess(),'unknown')

    def test_visual_mismatch_is_distinct_from_unknown(self):
        for value,expected in [('no','not_met'),('unknown','unknown'),('yes','met')]:
            self.assertEqual(self.assess([{'kind':'visual'}],{'state':value,'observation':'frame read'}),expected)
        self.assertEqual(self.assess([{'kind':'visual'}],{'state':'yes'}),'unknown')
        self.assertEqual(self.assess([]),'unknown')

    def test_worker_claim_cannot_change_parent_verdict(self):
        row=dict(acb_id='p',status='FAILED',current_policy_revision=1,verified_progress={},acceptance_criteria=['placed'])
        child=dict(kernel_task_id='k',report={'ok':True,'result':'placed'},
                   native_verification={'sensor_task':'s','assessments':{'placed':'not_met'}})
        answer=parent_report(row,child)
        self.assertFalse(answer['ok'])
        self.assertEqual(answer['result_source'],'kernel_policy_return')
        self.assertEqual(answer['acceptance']['assessments'],{'placed':'not_met'})

    def test_caller_rules_are_typed_and_part_of_request_identity(self):
        with self.assertRaises(AgenticError):
            arguments('acb_create',{'goal':'g','sdk_checks':[[{'kind':'translation'}]]})
        with tempfile.TemporaryDirectory() as directory:
            store=ControlStore(Path(directory))
            args=('chat','req','g',['goal'],{})
            first=store.create(*args,sdk_checks=[self.checks])
            self.assertEqual(first['sdk_checks'],[self.checks])
            changed=copy.deepcopy(self.checks)
            changed[1]['delta_m'][2]=.03
            with self.assertRaises(AgenticError):
                store.create(*args,sdk_checks=[changed])
            with self.assertRaises(AgenticError):
                store.create(*args,sdk_checks=[self.checks,self.checks])

    def test_planner_clarification_retains_the_actual_reason(self):
        with self.assertRaises(AgenticError) as caught:
            parent_policy({'content':json.dumps({'clarification':'No current depth.'})})
        self.assertEqual(caught.exception.code,'clarification')
        self.assertIn('No current depth.',str(caught.exception))
