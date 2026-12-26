"""Offline geometry, arithmetic and dispatch checks for M4 Pro activation tiles."""
from pathlib import Path
import re
import unittest

if __package__:
    from . import fast_activation as fast
else:
    import fast_activation as fast

ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/tiles"


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p: (ROOT / f"{p}.metal").read_text() for p in (166, 176, 186)}
        cls.outputs = {p: fast.convert(p, src) for p, src in cls.sources.items()}

    def test_pins(self):
        self.assertEqual(tuple(self.sources), fast.PASSES)
        for p, src in self.sources.items():
            for wrong in (src + " ", self.outputs[p], ""):
                with self.assertRaises(ValueError):
                    fast.convert(p, wrong)
            with self.assertRaises(ValueError):
                fast.convert(168, src)

    def test_mapping(self):
        # The original lane owns its column in all eight row pairs.
        for stride in (16, 32):
            reference = sorted((lane % 16 * stride + lane // 16 + 2*i, lane // 16 + 2*i)
                               for lane in range(32) for i in range(8))
            actual = []
            for lane in range(32):
                row = (lane // 16)*4 + lane//2 % 4
                col = (lane//8 % 2)*4 + lane%2*2
                for i in range(8):
                    r, c = fast.coords(i)
                    actual.append(((col+c)*stride + row+r, row+r))
                    self.assertEqual(fast.element("B", i),
                                     f"B_{r}{c-c%2}.thread_elements()[{c%2}]")
            self.assertEqual(sorted(actual), reference)

    def test_matrix_order_and_stores(self):
        for p, (n, finals, packed) in {166: (768, 8, 24), 176: (1184, 12, 36),
                                       186: (96, 4, 3)}.items():
            old, new = self.sources[p], self.outputs[p]
            self.assertEqual(new.count("simdgroup_multiply_accumulate("), n)
            self.assertEqual(new.count("simdgroup_barrier("), finals*2)
            self.assertEqual(new.count("simdgroup_store("), finals*4)
            self.assertEqual(new.count("fg401_activation(pixels["), packed*8)
            self.assertNotRegex(new, r"\b(?:mma[ABC]|activationRows)\b")
            for marker in ("simdgroup_multiply_accumulate(", "simdgroup_load(a0,",
                           "simdgroup_load(a8,", "reinterpret_cast<device uchar*>",
                           "reinterpret_cast<device ushort*>", "fg401_encode_fp8("):
                self.assertEqual([x for x in old.splitlines() if marker in x],
                                 [x for x in new.splitlines() if marker in x])
            bases = re.findall(r"uint off = (v\d+) .*?\* (\d+)u", old)
            loaded = re.findall(r"fg401_activation\(pixels\[(v\d+) .*?\*(\d+) ", new)
            self.assertEqual(loaded, [x for x in bases for _ in range(8)])
            # Every output readback, including both barriers, is kept verbatim.
            blocks = re.findall(r"        simdgroup_store\(acc\d+_00,.*?"
                                r"mmaResult\[.+?\n        simdgroup_barrier[^\n]*", new, re.S)
            self.assertEqual(len(blocks), finals)
            for block in blocks:
                self.assertIn(block, old)
            body = new[new.index("uint predecessor"):]
            self.assertEqual(set(re.findall(r"\bv\d+\b", body)),
                             set(re.findall(r"\b(v\d+) = ", body)))

    def test_pointwise(self):
        old, new = self.sources[176], self.outputs[176]
        self.assertEqual(new.count("as_type<uint>(max("), 64)
        self.assertEqual(new.count("fg401_decode_fp8(pixels["), 40)
        self.assertEqual(new.count("fg401_decode_fp8((scratch["), 8)
        self.assertEqual(new.count("while (true)"), 1)
        # Match the selectors by original index, independently of emitter order.
        blocks = old.split("    while (true) {")[1:13]
        self.assertEqual(len(blocks), 12)
        for j, block in enumerate(blocks):
            selectors = [dict(re.findall(r"== (\d)u \? (v\d+) :", line))
                         for line in block.splitlines() if line.count(" ? ") == 8]
            for i, dst in selectors[0].items():
                src = re.search(rf"{dst} = \(predecessor == \d+u \? (v\d+)", block)[1]
                expr = (f"max(as_type<float>({src}), 0.000000e+00)" if j < 8 else
                        f"as_type<float>({selectors[1][i]}) + as_type<float>({src})")
                self.assertIn(f"{dst} = as_type<uint>({expr});", new)


if __name__ == "__main__":
    unittest.main()
