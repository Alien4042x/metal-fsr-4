import unittest
from queue_report import decode


class StampTest(unittest.TestCase):
    def test_samples(self):
        rows=[dict(seq=s,freq=1000,t0=x,t1=x,t2=x+2,t3=x+4,t4=x+8,t5=x+9,
                   head_ms=0,mid_ms=2,tail_ms=1) for s,x in [(2,0),(3,9)]]
        self.assertEqual(decode(rows,1)[1]['head_dx'],0)
        for update in (dict(seq=2),dict(freq=0),dict(t0=8),dict(t1=15),dict(t5=17),dict(tail_ms='nan')):
            with self.assertRaises(ValueError):
                decode([rows[0],{**rows[1],**update}],1)
        with self.assertRaises(ValueError):
            decode(rows[:-1],1)
        with self.assertRaises(KeyError):
            decode([rows[0],{}],1)
