"""Negative controls using a saved Cube timing run. Never launches Wine."""
from pathlib import Path
import tempfile
import unittest
from overlap_report import timings, presentation


class OverlapTests(unittest.TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[3] / '.local/hud-probe/kcd2-fg401/overlap'
        self.ref = base / 'pilot'
        if not self.ref.is_dir():
            self.skipTest('timing fixture unavailable')
        tmp = tempfile.TemporaryDirectory(dir=base)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        for n in ('frames.csv','cadence.csv','dxgi.log','game.log'):
            (self.folder/n).write_bytes((self.ref/n).read_bytes())

    def test_complete(self):
        self.assertEqual(len(timings(self.folder,10,False)),60)
        with self.assertRaises(ValueError):
            timings(self.folder,10,True)

    def test_worker_trace(self):
        for name, async_mode in [('workerCompute',True),('workerDirect',False)]:
            data=self.ref.parent/name
            if not data.is_dir():
                self.skipTest('saved worker trace unavailable')
            rows=timings(data,144,async_mode,True)
            with self.assertRaises(ValueError):
                timings(data,144,async_mode,False)
            for x in rows:
                if x['mode']=='worker':
                    self.assertFalse(x['same_tid'])
                    self.assertEqual(x['same_queue'],int(not async_mode))
                    self.assertEqual(x['queue_type'],2 if async_mode else 0)
            output=presentation(data,rows,24)
            self.assertEqual(output['off']['generated'],0)
            self.assertEqual(output['worker']['game_ok'],output['worker']['generated'])

    def test_invalid_fence_log(self):
        from queue_check import check
        for mode in ('direct','compute'):
            text=(self.ref.parent/(mode+'-fence.log')).read_text()
            check(text,mode)
            for broken in (text.replace('13579bdf','00000000'),text.replace(' PASS ',' FAIL '),''):
                with self.assertRaises(ValueError):
                    check(broken,mode)

    def test_corruption(self):
        for file,old,new in [('dxgi.log','SPLIT seq=3 ','SPLIT seq=4 '),
                              ('dxgi.log','SPLIT seq=7 ','NO_DATA seq=7 '),
                              ('game.log','v07_i8_performance','other'),
                              ('game.log','stats_count=50 ','stats_count=49 '),
                              ('game.log','scale=0','scale=1'),
                              ('cadence.csv','720,1,0,0,0,0,0,0,','720,1,0,0,0,0,0,1,')]:
            p=self.folder/file
            text=p.read_text()
            self.assertIn(old,text)
            p.write_text(text.replace(old,new,1))
            with self.assertRaises(ValueError):
                timings(self.folder,10,False)
            p.write_text(text)


if __name__ == "__main__":
    unittest.main()
