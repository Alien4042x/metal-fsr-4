import tempfile
import unittest
from pathlib import Path

import lead
import transfer_timeline as transfer


class TransferTests(unittest.TestCase):
    def setUp(self):
        self.game = "SCENE_CLOCK hr=00000000 gpu=1000 cpu=1100 hz=1000000\nTRANSFER_SEPARATE scene=1\n"
        self.fg = "COMPUTE_CLOCK hr=00000000 gpu=2000 cpu=2100\n"
        for i in range(1,33):
            end = i*30000
            self.game += (
                f"SCENE_STAMP seq={i} freq=1000000 start={end-8000} end={end} "
                f"display={end+4000} hud={end+5000}\n"
                f"TRANSFER_STAMP seq={i} begin={end} read={end+350} upload={end+3500} "
                f"enter={end+600} mapped={end+600} returned={end+3200} unmapped={end+3200}\n"
                f"TRANSFER_METAL seq={i} alias_ns=30000 encode_ns=70000 submit_ns=100000 "
                "start_ns=300000 end_ns=2300000 complete_ns=2400000\n"
                f"DLL_NATIVE_FRAME frame={i} gpu_ms=2.000000\n")
            ticks = ' '.join(f't{j}={end+6000+1000*j}' for j in range(6))
            self.fg += f"test STAMP seq={i} freq=1000000 {ticks}\n"

    def test_components_and_zero_wait(self):
        group=transfer.summarize(self.game,self.fg,32,16)['56']
        self.assertEqual(group['n'],6)
        parts=group['mean']
        self.assertEqual(parts['total_ms'],6)
        self.assertEqual(parts['queue_ms'],.2)
        self.assertEqual(parts['to_cpu_ms'],.15)
        self.assertEqual(parts['map_ms'],0)
        self.assertAlmostEqual(sum(parts.values()),12)

    def test_incomplete_or_unrelated_evidence(self):
        for a,b in [('scene=1','scene=0'),('TRANSFER_STAMP seq=1 ','missing '),
                    ('TRANSFER_METAL seq=1 ','TRANSFER_METAL seq=3 '),
                    ('start_ns=300000','start_ns=0'), ('gpu_ms=2.000000','gpu_ms=0'),
                    ('end_ns=2300000','end_ns=2200000'), ('enter=30600','enter=30100'),
                    ('read=30350','read=30350 read=30350'),('mapped=30600 ','')]:
            with self.subTest(a=a), self.assertRaises(ValueError):
                transfer.summarize(self.game.replace(a,b,1),self.fg,32,16)

    def test_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for loader in (True,False):
                for native in (True,False):
                    (p/lead.app.probe.LOADER).write_bytes(b'TRANSFER_STAMP seq=' if loader else b'')
                    (p/'native.dylib').write_bytes(b'TRANSFER_METAL seq=' if native else b'')
                    for timeline in (True,False):
                        if loader!=native or loader and not timeline:
                            with self.assertRaises(ValueError):
                                lead.transfer_mode(p,timeline)
                        else:
                            self.assertEqual(lead.transfer_mode(p,timeline),loader)
