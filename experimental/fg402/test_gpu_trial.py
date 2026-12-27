import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gpu_trial import cache_colors, gp, residual, rewrite


class GpuTrialTests(unittest.TestCase):
    def test_only_unfiltered_skip_inputs_reused(self):
        for p in residual.PASSES:
            shape=residual.layout(p)
            base='\n'.join(residual.body(shape,True))
            tuned='\n'.join(residual.body(shape,True,reuse=True))
            self.assertEqual(tuned.count('float v=float(x'),16)
            self.assertEqual(tuned.count('float v=float(fg401_activation(src[pitch+16+off]))'),
                             (shape['WIDTH']-2)*8)
            self.assertEqual(base.count('float v=float(x'),0)
            for i in range(shape['WIDTH']-2):
                self.assertNotIn(f'float v=float(x{i}',tuned)
            with self.assertRaises(ValueError):
                list(residual.body(shape,reuse=True))

    def test_reject_drift_and_missing_data(self):
        with self.assertRaises(ValueError):
            cache_colors('no taps')
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'compact').mkdir()
            (root/'compact'/f'{residual.PASSES[0]}.metal').write_text('unexpected')
            with self.assertRaisesRegex(ValueError,'unexpected residual'):
                rewrite(root,lambda kind:{})
            with patch.object(gp,'WORK',root):
                (root/'inputs').mkdir()
                with self.assertRaises(FileNotFoundError):
                    gp.replay([root/'gpu.dylib'],1)
                (root/'inputs/early-weights.bin').write_bytes(b'')
                with self.assertRaisesRegex(ValueError,'truncated'):
                    gp.replay([root/'gpu.dylib'],1)

    def test_tile_covers_all_profile_taps(self):
        # Include both integer roundings of the input resolution and half ties.
        for extent in (3440,1440):
            for n,d in ((2,3),(10,17),(1,2),(1,3)):
                for dim in {extent*n//d,(extent*n+d-1)//d}:
                    for jitter in (-.5,0,.5):
                        def center(x):
                            return round((x+.5)*dim/extent-.5+jitter)
                        for x in range(0,extent,16):
                            self.assertLessEqual(center(x+15)-center(x)+3,16)
