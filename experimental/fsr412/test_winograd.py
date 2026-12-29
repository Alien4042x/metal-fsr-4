"""CPU checks for the opt-in Lite convolution and the fixed 3440x1440 layout."""
import json
from pathlib import Path
import tempfile
import unittest

from lite import BASE, digest
from matrix import generate, STAGES
from winograd import transform_weights


class WinogradTests(unittest.TestCase):
    def test_patch_basis(self):
        # Each of nine output channels selects one tap of input channel 0.
        # Check all 16 possible unit impulses, including the edge of the halo.
        w = [0] * (9 * 256)
        for tap in range(9):
            w[tap * 256 + tap * 16] = -127 if tap % 2 else 127
        filt, bound = transform_weights(w)
        self.assertLess(bound, 2**24)
        bt = ((1,0,-1,0), (0,1,1,0), (0,-1,1,0), (0,1,0,-1))
        at = ((1,1,1,0), (0,1,-1,-1))
        for y in range(4):
            for x in range(4):
                for tap in range(9):
                    for j in range(2):
                        for i in range(2):
                            total = sum(at[j][r]*at[i][s]*bt[r][y]*bt[s][x]*
                                        filt[(4*r+s)*256+16*tap] for r in range(4) for s in range(4))
                            hit = (y-j, x-i) == divmod(tap, 3)
                            self.assertEqual(total, 4*w[tap*256+16*tap] if hit else 0)

    def test_reject_unsafe_filters(self):
        for data in ([0]*2303, [128]*2304, [-128]*2304):
            with self.assertRaises(ValueError):
                transform_weights(data)

    def test_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)/'graph'
            with self.assertRaises(ValueError):
                generate(BASE/'direct', root, ['pass1'], winograd=True)
            generate(BASE/'direct', root, STAGES, winograd=True)
            graph = json.loads((root/'graph.json').read_bytes())
            self.assertEqual(graph['winograd'], ['pass1','pass2','post'])
            for mode in ('standard', 'ultra'):
                plan = graph['networks']['lite'][mode]
                self.assertEqual(plan['dispatch'][5], [27,180])
                self.assertEqual(plan['dispatch'][9], [215,90])
                self.assertEqual(graph['modules'][plan['order'][9]]['local'], [64,1,1])
                for i,key in enumerate(plan['order']):
                    name = key+'.metal'
                    src = (root/name).read_text()
                    self.assertEqual(digest(src.encode()), graph['modules'][key]['msl_sha256'])
                    if i in (2,5,9):
                        self.assertIn('winograd16<', src)
                        self.assertNotRegex(src, r'@[A-Z]|#if WINOGRAD')
                    else:
                        self.assertEqual(src, (BASE/'matrix'/name).read_text())

    def test_tile_coverage(self):
        # Account for the last four unused columns in the low-resolution pass.
        low = [(group*32 + simd*16 + row*2 + p%2, p//2)
               for group in range(27) for simd in range(2)
               for row in range(8) for p in range(4)]
        active = [xy for xy in low if xy[0] < 860]
        self.assertEqual(len(active), 860*2)
        self.assertEqual(len(set(active)), len(active))
        post = [(((lane>>2)&3)*4 + (p&1)*2 + (lane&1),
                 simd*8 + (lane>>4)*4 + (p>>1)*2 + ((lane>>1)&1))
                for lane in range(32) for simd in range(2) for p in range(4)]
        self.assertEqual(set(post), {(x,y) for x in range(16) for y in range(16)})


if __name__ == '__main__':
    unittest.main()
