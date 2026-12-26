"""Offline checks for M4 Pro half-fragment reuse against the pinned tile sources."""
from pathlib import Path
import re
import unittest

if __package__:
    from . import fast_fp16
else:
    import fast_fp16


ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/tiles"
# MMA instructions after expanding K, distinct A/B loads, planes.
SHAPES = {156: (384, 160, 3), 188: (288, 216, 1)}


def trace(src):
    """Expand the original two-step loops and resolve both operands at each MMA."""
    def unroll(m):
        return "".join(re.sub(r"\bk\b", k, m[1]) for k in ("0u", "8u"))

    flat = re.sub(r"for \(uint k=0; k<16; k\+=8\) \{([^{}]*)\}", unroll, src)
    loads = {}
    for line in flat.splitlines():
        if m := re.search(r"simdgroup_load\((\w+), (.*)\);", line):
            loads[m[1]] = m[2]
        if m := re.search(r"simdgroup_multiply_accumulate\((\w+), (\w+), (\w+), (\w+)\);", line):
            yield m[1], loads[m[2]], loads[m[3]], m[4]


class FastFP16Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = {p: (ROOT / f"{p}.metal").read_text() for p in SHAPES}
        cls.dst = {p: fast_fp16.convert(p, src) for p, src in cls.src.items()}

    def test_schedule_and_addresses(self):
        for p, (ops, count, _) in SHAPES.items():
            with self.subTest(p=p):
                src, dst = self.src[p], self.dst[p]
                self.assertEqual(list(trace(dst)), list(trace(src)))
                self.assertEqual(dst.count("simdgroup_multiply_accumulate("), ops)
                self.assertEqual(dst.count("simdgroup_load("), count)
                self.assertEqual(src.split("    threadgroup half mmaA")[0],
                                 dst.split("    threadgroup float mmaResult" if p == 188
                                           else "    uint waveLane")[0])
                # All arithmetic defining the SSA addresses survives unchanged.
                for line in dst.split("// block 0")[1].split("predecessor = 0u;")[0].splitlines():
                    if re.match(r"        v\d+ = ", line):
                        self.assertIn(line + "\n", src)
                variables = set(re.findall(r"\bv\d+\b", dst))
                self.assertEqual(variables, set(re.findall(r"\b(v\d+) = ", dst)))
                self.assertEqual(variables, set(re.findall(r"^    \w+ (v\d+);", dst, re.M)))

    def test_bias_rows(self):
        for p, (_, _, planes) in SHAPES.items():
            with self.subTest(p=p):
                bases = re.findall(r"= initializer\[\(\(\((v\d+) \+ \(\(waveLane \+ 0u", self.src[p])
                self.assertEqual(len(bases), 2 * planes)
                for i, base in enumerate(bases):
                    for row in (0, 8):
                        for col in (0, 8):
                            for e in range(2):
                                self.assertIn(f"acc{i*8}_{row}{col}.thread_elements()[{e}] = "
                                              f"as_type<float>(initializer[({base} >> 2) + row + {row}u]);",
                                              self.dst[p])

    def test_store_permutation(self):
        p, stride = 156, 2097664
        dst = self.dst[p]
        self.assertLess(dst.rindex("simdgroup_load("), dst.index("dst[base+"))
        stores = re.findall(r"dst\[base\+(\d+)u\] = \(x\+(\d+)u<extent.x && y<extent.y\)"
                            r".*?acc(\d+)_(\d)(\d).thread_elements\(\)\[(\d)\]", dst)
        planes = SHAPES[p][2]
        self.assertEqual(len(stores), 16 * planes)
        # Compare the output element and padding predicate to the
        # former scalar writes for every lane and channel of each bank.
        actual = set()
        expected = set()
        for lane in range(32):
            row = (lane >> 1 & 3) + (lane >> 4) * 4
            col = 2 * (lane & 1) + 4 * (lane >> 3 & 1)
            for store in stores:
                off, dx, bank, r, c, e = map(int, store)
                actual.add((bank, r+row, c+col+e, off+16*col+row, dx+col))
            for bank in range(0, 16 * planes, 8):
                tile, plane = divmod(bank // 8, planes)
                x = lane % 16 + tile * 16
                for channel in range(lane // 16, 16, 2):
                    expected.add((bank, channel, lane % 16, stride*plane+16*x+channel, x))
        self.assertEqual(actual, expected)
        self.assertEqual(dst.count("simdgroup_barrier("), 0)

    def test_preserve_lds(self):
        for pattern in (r"simdgroup_store\(acc\d+_00,.*?local_10\[\d+u\] = v\d+;\n(?: +local_10.*?;\n){7}",
                        r"predecessor = 0u;.*"):
            original = re.findall(pattern, self.src[188], re.S)
            self.assertTrue(original)
            self.assertEqual(re.findall(pattern, self.dst[188], re.S), original)

    def test_pins(self):
        self.assertEqual(set(fast_fp16.PASSES), set(SHAPES))
        for p, src in self.src.items():
            for bad in ("", src+" ", self.dst[p], src.replace("true);", "false);", 1)):
                with self.assertRaises(ValueError):
                    fast_fp16.convert(p, bad)
        with self.assertRaises(ValueError):
            fast_fp16.convert(158, self.src[156])


if __name__ == "__main__":
    unittest.main()
