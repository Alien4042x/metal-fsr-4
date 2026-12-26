"""Verify the generated pass2 matrix tables against the saved direct shaders."""
import json
import re
import unittest

from lite import BASE
from pass2 import transform


class RepackingTests(unittest.TestCase):
    def test_pass2_tables(self):
        root = BASE / 'direct'
        net = json.loads((root / 'graph.json').read_text())['networks']['lite']
        for preset in ('standard', 'ultra'):
            key = net[preset]['order'][5]
            source = (root / (key + '.metal')).read_text()
            with self.assertRaises(ValueError):
                transform(source + ' ', key)
            generated = transform(source, key)
            for symbol, name, taps, inputs, outputs in (
                ('_1706', 'spatialW', 9, 16, 16),
                ('_1707', 'expandW', 1, 32, 64),
                ('_1708', 'projectW', 1, 64, 32),
            ):
                with self.subTest(preset=preset, table=name):
                    line = next(s for s in source.splitlines() if symbol + ' = ' in s)
                    original = b''.join(int(v).to_bytes(4, 'little') for v in re.findall(r'(\d+)u', line))
                    table = generated.split('constant half2 ' + name + '[')[1].split('};')[0]
                    pairs = re.findall(r'half2\((-?\d+),(-?\d+)\)', table)
                    self.assertEqual(len(pairs) * 2, taps * inputs * outputs)
                    # Invert the layout, starting at each original (tap, output, input).
                    restored = []
                    for t in range(taps):
                        for n in range(outputs):
                            for k in range(inputs):
                                tile = ((t * inputs + k) // 8 * outputs + n) // 8
                                lane = (k & 4) * 4 + (n & 4) * 2 + (k & 3) * 2 + (n & 2) // 2
                                restored.append(int(pairs[tile * 32 + lane][n % 2]))
                    self.assertEqual(restored, list(memoryview(original).cast('b')))


if __name__ == '__main__':
    unittest.main()
