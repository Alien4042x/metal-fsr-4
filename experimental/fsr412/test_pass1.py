"""CPU checks for the pass1 generator, using the local direct Lite assets."""
import json
import re
import unittest

from lite import BASE
from pass1 import PINS, transform


class Pass1Tests(unittest.TestCase):
    def test_fragment_layout(self):
        # Compare with the independently imported initializer, including
        # every input/output transpose and signed byte in both models.
        folder = BASE / 'direct'
        graph = json.loads((folder / 'graph.json').read_bytes())
        for mode in ('standard', 'ultra'):
            plan = graph['networks']['lite'][mode]
            key = plan['order'][2]
            self.assertIn(key, PINS)
            self.assertEqual(graph['modules'][key]['local'], [64, 2, 1])
            self.assertEqual(plan['dispatch'][2], [54, 180])
            source = (folder / (key + '.metal')).read_text()
            generated = transform(source, key)
            with self.assertRaises(ValueError):
                transform(source + ' ', key)
            self.assertNotIn('@', generated)
            pairs = re.findall(r'half2\((-?\d+),(-?\d+)\)', generated)
            self.assertEqual(len(pairs), 52 * 32)
            data = memoryview((folder / (mode + '.bin')).read_bytes()).cast('b')
            for tile in range(52):
                if tile < 36:
                    tap, bank = divmod(tile, 4)
                    offset, width, outputs = 1152 + tap * 256, 16, 2
                elif tile < 44:
                    bank, offset, width, outputs = tile - 36, 3584, 16, 4
                else:
                    bank, offset, width, outputs = tile - 44, 4224, 32, 2
                k, n = divmod(bank, outputs)
                for i in range(8):
                    for j in range(8):
                        lane = (i // 4) * 16 + (j // 4) * 8 + (i % 4) * 2 + (j % 4) // 2
                        expected = data[offset + (n * 8 + j) * width + k * 8 + i]
                        self.assertEqual(int(pairs[tile * 32 + lane][j % 2]), expected)

    def test_tile_coverage(self):
        # Each lane owns two adjacent channels. Cover all bytes of the
        # original 32x4x16 tensor and 16x2x32 downsample, with no collisions.
        full, low = set(), set()
        for sg in range(4):
            for lane in range(32):
                row = ((lane >> 1) & 3) + ((lane >> 4) * 4)
                col = 2 * (lane & 1) + 4 * ((lane >> 3) & 1)
                x, y = (sg & 1) * 16 + row * 2, (sg >> 1) * 2
                for i in range(4):
                    for e in range(2):
                        low.add((x // 2, y // 2, i * 8 + col + e))
                        for k in range(2):
                            full.add((x + i % 2, y + i // 2, k * 8 + col + e))
        for got, w, h, c in ((full, 32, 4, 16), (low, 16, 2, 32)):
            self.assertEqual(got, {(i, j, k) for i in range(w) for j in range(h) for k in range(c)})


if __name__ == '__main__':
    unittest.main()
