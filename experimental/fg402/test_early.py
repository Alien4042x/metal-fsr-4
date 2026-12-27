import unittest
from early import verify_trace,verify_stage


class EarlyTests(unittest.TestCase):
    sample=' EARLY_FG id=2 recorded=1 submitted=1 record_us=560 lead_us=0\n'
    total=' EARLY_TOTAL recorded=21 submitted=21\n'
    event=' INPUT_HANDOFF id=60 value=60 released=1\n INPUT_STAGE id=60 signal=first completed=1\n'

    def test_require_submission(self):
        self.assertEqual(verify_trace('',False,24)['submitted'],0)
        self.assertEqual(verify_trace(self.sample+self.total,True,24)['submitted'],21)
        for bad in ('',self.sample,self.total,self.sample*2+self.total,self.sample+self.total*2,
                    self.sample+self.total.replace('submitted=21','submitted=20'),
                    self.sample.replace('lead_us','bad')+self.total,
                    self.sample+self.total+' ERROR submission=failed\n'):
            with self.assertRaises(ValueError):
                verify_trace(bad,True,24)

    def test_signal(self):
        self.assertEqual(verify_stage(self.event,True)['released'],1)
        self.assertEqual(verify_stage(self.event.replace('released=1','released=0'),True)['released'],0)
        for bad in ('',self.event.replace('completed=1','completed=0'),self.event.replace('STAGE id=60','STAGE id=5')):
            with self.assertRaises(ValueError):
                verify_stage(bad,True)
