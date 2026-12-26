"""Offline checks for pass 3, using the two saved direct translations."""
from pathlib import Path
import re
import unittest

if __package__:
    from .pass3 import PROFILES, transform
else:
    from pass3 import PROFILES, transform


DIRECT = Path(__file__).resolve().parents[2] / '.local/fsr412/direct'
LANES = [(4*(i//16) + i//2 % 4, 2*(i//8 % 2) + i % 2) for i in range(32)]


class Pass3Tests(unittest.TestCase):
    def test_weights(self):
        for key in PROFILES:
            src = (DIRECT / f'{key}.metal').read_text()
            with self.assertRaises(ValueError):
                transform(src + ' ', key)
            code = transform(src, key)
            self.assertEqual(code.count('simdgroup_multiply_accumulate('), 528)
            tiles = re.findall(r'InitializerBuffer \+ (\d+) \+ col\*(\d+) \+ row;', code)
            offsets = [int(base) + (2*pair + e)*int(stride) + row
                       for base, stride in tiles for row, pair in LANES for e in (0, 1)]
            expected = [(13952, 16256), (16384, 18432), (18688, 20736), (20864, 22912)]
            self.assertEqual(sorted(offsets), [i for lo, hi in expected for i in range(lo, hi)])

    def test_partial_strip(self):
        # 860 source pixels. The last active SIMD group has four invalid rows.
        for key in PROFILES:
            code = transform((DIRECT / f'{key}.metal').read_text(), key)
            blocks = re.findall(r'if \(x \+ (\d+) < extent.x\) \{([^}]+)\}', code)
            self.assertEqual(len(blocks), 16)
            writes = []
            for dx, body in blocks:
                stores = re.findall(r'dst\[(\d+)\] = .*?skip\[(\d+)\]', body)
                self.assertEqual(len(stores), 2)
                for dst, skip in stores:
                    self.assertEqual(dst, skip)
                    for first in range(0, 860, 32):
                        for row, pair in LANES:
                            x = first + row
                            if x + int(dx) < 860:
                                writes.append(x*16 + pair + int(dst))
            # Two output rows, 16 channels per pixel, stored as signed pairs.
            expected = [y*1922*8 + i for y in range(2) for i in range(1720*8)]
            self.assertEqual(sorted(writes), expected)


if __name__ == '__main__':
    unittest.main()
