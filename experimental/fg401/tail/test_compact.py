"""Offline checks for the combined Metal programs in the stem mode."""
from pathlib import Path
import re
import unittest
import numpy as np
from run import probe
import compact

ROOT = probe.OUT / 'tail'


def quantize(bits):
    # Mirror quantize_e4m3's unsigned bit arithmetic at float32 precision.
    mag = bits & 0x7fffffff
    normal = np.minimum(0x43e00000, (mag + 0x7ffff + ((mag >> 20) & 1)) & 0xfff00000)
    small = np.minimum(mag, 0x3c800000).view(np.float32)
    sub = (np.rint(small * 512.) / 512.).view(np.uint32)
    rounded = np.where(mag < 0x3c800000, sub, normal)
    signed = (rounded | (bits & 0x80000000)).view(np.float32)
    return np.where(mag >= 0x7f800000, np.nan, signed).astype('<f2')


class CompactTests(unittest.TestCase):
    def test_rounding(self):
        # Encode each positive midpoint, the floats on either side, and negatives.
        grid = np.array([b/512 if b < 8 else (1 + b%8/8)*2**(b//8-7)
                         for b in range(127)], np.float32)
        cuts = ((grid[:-1] + grid[1:]) / 2).view(np.uint32)
        bits = np.concatenate((cuts-1, cuts, cuts+1, np.array(
            [0, 1, 0x7f7fffff, 0x7f800000, 0x7fc00000], np.uint32)))
        ties = grid[:-1:2].repeat(2)
        ties[1::2] = grid[2::2]
        expected = np.concatenate((grid[:-1], ties, grid[1:], [0, 0, 448, np.nan, np.nan]))
        for sign in (0, 0x80000000):
            result = quantize(bits | sign)
            wanted = (-expected if sign else expected).astype('<f2')
            np.testing.assert_array_equal(result, wanted)
            np.testing.assert_array_equal(np.signbit(result[result == 0]), bool(sign))

    def test_lookup(self):
        words = compact.lookup().split('{')[1].split('}')[0]
        lut = np.array(words.split(','), dtype='<u2').view('<f2')
        self.assertEqual(len(lut), 256)
        for b, value in enumerate(lut):
            mag = b & 127
            if mag == 127:
                self.assertTrue(np.isnan(value))
                continue
            self.assertEqual(np.signbit(value), b >= 128)
            ref = mag/512 if mag < 8 else (1 + mag%8/8)*2**(mag//8-7)
            self.assertEqual(abs(float(value)), ref)

    def test_combined_programs(self):
        names = probe.tail_files('stem')
        ids = {int(Path(n).stem) for n in names if n.startswith('compact/')}
        self.assertEqual(len(ids), 39)
        self.assertEqual(ids, set(probe.COMPACT))
        self.assertEqual(len(names), 183)
        self.assertFalse(any(n.startswith('compact/') for n in probe.tail_files('tiles')))
        compact.generate(ROOT, verify=True)
        for p in ids:
            with self.subTest(p=p):
                old = (ROOT / 'matrix' / f'{p}.metal').read_text()
                new = (ROOT / 'compact' / f'{p}.metal').read_text()
                with self.assertRaises(ValueError):
                    compact.convert(p, old + ' ')
                if p in compact.residual.PASSES:
                    self.assertIn(compact.lookup() + compact.QUANTIZE, new)
                    self.assertGreater(new.count('quantize_e4m3('), 1)
                    continue
                banks = set(re.findall(r'simdgroup_float8x8 acc(\d+)_00;', new))
                self.assertGreater(len(banks), 0)
                self.assertEqual(new.count('simdgroup_load(acc'), 4 * len(banks))
                self.assertEqual(new.count('simdgroup_store(acc'), 4 * len(banks))
                self.assertEqual(new.count('simdgroup_multiply_accumulate('),
                                 old.count('simdgroup_multiply_accumulate('))


if __name__ == '__main__':
    unittest.main()
