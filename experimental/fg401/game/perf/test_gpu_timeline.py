import unittest

import gpu_timeline
import lead


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.scene = "SCENE_CLOCK hr=00000000 gpu=1000 cpu=1100 hz=1000000\n"
        self.fg = "COMPUTE_CLOCK hr=00000000 gpu=2000 cpu=2100\n"
        for i in range(32):
            # At 1 MHz each period is 30 ms. The previous FG job ends
            # 3 ms into the next period. Move the second load clear of it.
            base = (i+1)*30000
            a = base + (1000 if i < 16 else 4000)
            self.scene += f"SCENE_STAMP seq={i+1} freq=1000000 start={a} end={a+8000}\n"
            ticks = [base+t for t in (16000, 17000, 22000, 23000, 32000, 33000)]
            self.fg += f"test STAMP seq={i+1} freq=1000000 " + " ".join(
                f"t{j}={v}" for j, v in enumerate(ticks)) + "\n"

    def test_preceding_job_only(self):
        data = gpu_timeline.analyze(self.scene, self.fg, 32, 16)
        self.assertEqual(data['48']['n'], 6)
        self.assertEqual(data['48']['mean']['overlap'], 2)
        self.assertEqual(data['56']['median']['overlap'], 0)
        self.assertEqual(data['56']['mean']['period'], 30)

    def test_reject_bad_evidence(self):
        for old, new in (('cpu=2100','cpu=2150'), ('hr=00000000','hr=80000000'),
                         ('seq=9 ', 'seq=8 '), ('t1=47000', 't1=0'),
                         ('freq=1000000', 'freq=0'), (' STAMP seq=3 ', ' missing seq=3 '),
                         ('t1=47000','t1=47000 t1=47000')):
            with self.subTest(old=old), self.assertRaises(ValueError):
                gpu_timeline.analyze(self.scene, self.fg.replace(old, new, 1), 32, 16)
        with self.assertRaises(ValueError):
            gpu_timeline.analyze(self.scene, self.fg + 'STAMP_INVALID\n', 32, 16)

    def test_uniform_queued_order_only(self):
        for order, stress, mode in [('AQ', True, 4), ('WW', True, 3), ('AA', False, 4), ('AA', True, 0)]:
            with self.assertRaisesRegex(ValueError, 'A or Q stress'):
                lead.run('bad',order,16,True,queue_mode=mode,dll='unused',stress=stress,gpu_timeline=True)
