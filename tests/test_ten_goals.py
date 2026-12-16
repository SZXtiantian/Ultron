import runpy
import unittest
from pathlib import Path


class IndependentTransfers(unittest.TestCase):
    def setUp(self):
        path=Path(__file__).resolve().parents[1]/'experiments/ladder/ten-goals/b05-ten.py'
        self.retry=runpy.run_path(str(path))['retry_unattempted']
        self.book=dict(active=None,attempts={},blocked={},completed={'prior':1})

    def test_requires_independent_progress(self):
        self.assertFalse(self.retry(self.book,'skipped',{'prior'}))
        self.book['completed']['other']=2
        self.assertTrue(self.retry(self.book,'skipped',{'prior'}))

    def test_no_second_pick_for_attempted_held_or_blocked_target(self):
        for item in (dict(active={'grip':'g'}),dict(attempts={'x':['grip']}),
                     dict(blocked={'x':'limit'}),dict(completed={'x':1})):
            self.assertFalse(self.retry(dict(self.book,**item),'x',set()))
