import runpy
import unittest
from pathlib import Path


class IndependentTransfers(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        self.retry=runpy.run_path(str(path))['retry_unattempted']
        self.book=dict(active=None,attempts={},blocked={},completed={'prior':1})

    def test_carry_suffix_has_no_new_pickup(self):
        folder=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals'
        resume=runpy.run_path(str(folder/'b05-ten.py'))['resume_transfer']
        point=dict(position_m=[.3,.1,.15],orientation_xyzw=[1.,0.,0.,0.],speed_scale=1.)
        code=resume((folder/'policy-all.py').read_text(),'source','plan',
                    dict(clearance=point,transit=point,open_steps=6))
        compile(code,'<suffix>','exec')
        self.assertNotIn('sdk.grasp.plan',code)
        self.assertNotIn('opening=0.0',code)
        self.assertIn('supported_by',code)

    def test_no_candidate_needs_independent_progress_and_remaining_budget(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        resume=runpy.run_path(str(path))['revisit_no_candidate']
        book=dict(self.book,blocked={'x':'no_legal_candidate'},attempts={'x':['a']},
                  elapsed=1.,calls=0,by_target={},stalls=0)
        self.assertFalse(resume(book,'x',{'prior'}))
        self.assertFalse(resume(dict(book,elapsed=181),'x',set()))
        self.assertTrue(resume(book,'x',set()))
        self.assertEqual(book['attempts']['x'],['a'])
        book['blocked']['x']='no_legal_candidate'
        self.assertFalse(resume(book,'x',set()))

    def test_requires_independent_progress(self):
        self.assertFalse(self.retry(self.book,'skipped',{'prior'}))
        self.book['completed']['other']=2
        self.assertTrue(self.retry(self.book,'skipped',{'prior'}))

    def test_no_second_pick_for_attempted_held_or_blocked_target(self):
        for item in (dict(active={'grip':'g'}),dict(attempts={'x':['grip']}),
                     dict(blocked={'x':'limit'}),dict(completed={'x':1})):
            self.assertFalse(self.retry(dict(self.book,**item),'x',set()))
