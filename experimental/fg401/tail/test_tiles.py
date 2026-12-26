"""Offline geometry, addressing, MMA and generated-source checks for the tile mode."""
from pathlib import Path
import re
import tempfile
import unittest

if __package__:
    from . import accumulate, residual, tiles
    from .. import probe
else:
    from run import probe
    import accumulate, residual, tiles

ROOT = probe.OUT / 'tail'


class TileTests(unittest.TestCase):
    def test_fragment_coordinates(self):
        coords = []
        for lane in range(32):
            row = ((lane >> 2) & 4) + ((lane >> 1) & 3)
            col = ((lane >> 2) & 2)*2 + (lane & 1)*2
            for r, c in residual.TILES:
                for e in range(2):
                    coords.append((8*c + col + e)*16 + 8*r + row)
        self.assertEqual(sorted(coords), list(range(256)))

    def test_layout(self):
        for p in residual.PASSES:
            with self.subTest(p=p):
                old = (ROOT / 'matrix' / f'{p}.metal').read_text()
                new = residual.convert(p, old)
                data = residual.layout(p)
                n = data['WIDTH']
                # First input offset, final output offset and convolution weight order
                # come from the original shader's SSA, independently of layout().
                first = 'v315' if n == 4 else 'v246'
                last = 'v9596' if n == 4 else 'v4656'
                for var, name in ((first, 'SRC'), (last, 'DST')):
                    offset = re.search(rf'\b{var} = v\d+ \+ (\d+)u;', old)
                    self.assertEqual(data[name], int(offset[1]) if offset else 0)
                self.assertEqual(re.findall(r'constants\[(\d+)u\]', old), [str(data['SHAPE'])]*2)
                taps = re.findall(r'simdgroup_load\(a0, decoded \+ (\d+) ', old)
                weights = re.findall(r'simdgroup_load\(a0, decoded\+(\d+),', new)[::2]
                self.assertEqual(taps, weights[:len(taps)])
                self.assertEqual(len(taps), (n-2)**2 * 9)
                self.assertEqual(len(weights), len(taps) + 4*n*n)
                self.assertEqual(new.count('simdgroup_multiply_accumulate('),
                                 2*old.count('simdgroup_multiply_accumulate('))
                self.assertEqual(new.count('dst[off]='), n*8)
                self.assertNotIn('threadgroup_barrier', new)
                self.assertNotIn('simdgroup_barrier', new)
                self.assertLessEqual(max(map(int, weights))+256, 10657152)
                stride = data['PLANE']
                self.assertGreaterEqual(abs(data['DST']-data['SRC']), n*stride)
                cols, rows = (27, 180) if n == 3 else (14, 90)
                self.assertLessEqual((rows+1)*data['PITCH']+cols*256+32, stride)
                with self.assertRaises(ValueError):
                    residual.convert(p, old + ' ')

    def test_relu_stores(self):
        src = (ROOT / 'matrix/154.metal').read_text()
        result = accumulate.output154(accumulate.convert(154, src))
        stores = re.findall(r'dst\[base\+(\d+)u\]=\(x\+(\d+)u.*local_10\[(\d+)\]', result)
        self.assertEqual(len(stores), 32)
        for i, (off, dx, slot) in enumerate(stores):
            x, plane, channel = i//16, (i//8)%2, i%8
            self.assertEqual(int(slot), i)
            self.assertEqual(int(dx), x*16)
            self.assertEqual(int(off)*2, plane*16684928+(x*16)*32+channel*4)
        with self.assertRaises(ValueError):
            accumulate.output154('')

    def test_paths_and_hashes(self):
        old = set(probe.tail_files('middle'))
        new = set(probe.tail_files('tiles'))
        self.assertEqual(len(new), 128)
        self.assertEqual(new-old, {f'tiles/{p}.metal' for p in range(154, 189, 2)})
        self.assertEqual(old-new, {f'matrix/{p}.metal' for p in range(154, 189, 2)})
        live = tiles.generate(ROOT, verify=True)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder/'matrix').symlink_to(ROOT/'matrix')
            self.assertEqual(tiles.generate(folder), live)
            (folder/'tiles/154.metal').write_text('corrupt')
            with self.assertRaises(ValueError):
                tiles.generate(folder, verify=True)


if __name__ == '__main__':
    unittest.main()
