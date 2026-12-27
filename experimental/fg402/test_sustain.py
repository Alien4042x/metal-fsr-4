import tempfile
import unittest
from pathlib import Path

from sustain import camera, counters, desktop, last_complete, policy, verify_waits


class SustainTests(unittest.TestCase):
    def test_schedule(self):
        self.assertEqual(camera.schedule('A',32),'A'*32)
        for args in [('Q',3),('AAQQ',8),('A',34)]:
            with self.assertRaises(ValueError):
                camera.schedule(*args)
        for base in (0,96):
            orders=[''.join(policy(i+base+j) for j in (0,32,64)) for i in range(0,1152,192)]
            self.assertEqual(set(orders),{'ABC','BCA','CAB','CBA','ACB','BAC'})

    def test_signal(self):
        trace=''.join(f' INPUT_PARK id={i} policy={p} blocked_us={us} wait_us=12000\n'
                      for i,p,us in [(16,'A',0),(48,'B',8500),(80,'C',8000)])
        self.assertEqual(verify_waits(trace,96,'cycle')['B'],[8.5])
        for bad in (trace[8:],trace*2,trace.replace('B ','C '),trace.replace('8500','0'),
                    trace.replace('blocked_us=0','blocked_us=1'),trace.replace('8000','18000')):
            with self.assertRaises(ValueError):
                verify_waits(bad,96,'cycle')

    def test_progress(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'cadence.csv'
            self.assertIsNone(last_complete(path))
            line=b'0,amd402,3440,1440,1720,720,1,0,1,0,1,1,0,00000000,0,00000000,0'
            path.write_bytes(line)
            self.assertIsNone(last_complete(path))
            path.write_bytes(line+b'\n456,amd402,3440,1440,1720,720,2,')
            self.assertEqual(last_complete(path),1)

    def test_telemetry(self):
        with self.assertRaises(ValueError):
            counters('"Device Utilization %"=0')
        text=('"Device Utilization %"=0\n+-o Client <class Test, id 0xab, busy 0>\n'
              '"IOUserClientCreator" = "pid 1, WindowServer"\n"accumulatedGPUTime"=0')
        self.assertEqual(counters(text),(0,{'0xab':(True,0)}))
        windows=[dict(steps=48,dxgi_fps=60-i) for i in range(5)]
        rows=[dict(error='test')]+[dict(frame=i*96+j,busy=90,window_ms_s=i*50)
                                   for i in range(4) for j in (16,48)]
        info=desktop(rows,windows)
        self.assertEqual(info['read_errors'],1)
        self.assertEqual(info['48'],dict(pairs=4,pearson_r=-1))
        self.assertIsNone(info['56']['pearson_r'])
        self.assertEqual(windows[0]['window_ms_s'],0)
        self.assertIsNone(windows[-1]['window_ms_s'])
