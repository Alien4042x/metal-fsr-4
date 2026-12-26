"""Offline matrix schedule and pixel mapping checks for fast pass 188."""
import re
import unittest

if __package__:
    from . import late
else:
    import late


class LateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = late.SOURCE.read_text()
        cls.dst = late.convert(cls.src)

    def test_pinned_input(self):
        with self.assertRaises(ValueError):
            late.convert(self.src.replace("v3905 = max(", "v3905 = min("))

    def test_live_chains(self):
        src, dst = self.src, self.dst
        self.assertEqual(src.split("    threadgroup float")[0], dst.split("    threadgroup float")[0])
        retained = [line for line in src.splitlines()
                    if re.search(r"acc[08]_0[08]", line) and "simdgroup_store" not in line]
        self.assertEqual(retained, [line for line in dst.splitlines()
                                    if "acc" in line and "simdgroup_store" not in line])
        live = set(re.findall(r"frag\d+", "\n".join(retained)))
        self.assertEqual(len(live), 180)
        self.assertEqual(dst.count("simdgroup_multiply_accumulate("), 144)
        loads = re.findall(r"simdgroup_load\((frag\d+), (.*)\);", src)
        self.assertEqual([(n, expr) for n, expr in loads if n in live],
                         re.findall(r"simdgroup_load\((frag\d+), (.*)\);", dst))
        addresses = re.findall(r"^        v\d+ = (?!.*mmaResult).*;", src.split("        predecessor = 0u;")[0], re.M)
        self.assertEqual(addresses, re.findall(r"^        v\d+ = .*;", dst.split("        simdgroup_store(")[0], re.M))
        names = set(re.findall(r"\bv\d+\b", dst))
        self.assertEqual(names, set(re.findall(r"^    \w+ (v\d+);", dst, re.M)))
        self.assertEqual(names, set(re.findall(r"^        (v\d+) = ", dst, re.M)))

    def test_softmax(self):
        src, dst = self.src, self.dst
        original = src[src.index("        v3905 ="):src.index("        predecessor = 3878u;")]
        self.assertIn(original, dst)
        self.assertEqual(dst.count("scratch["), 3)
        self.assertEqual(dst.count("simdgroup_barrier("), 1)
        self.assertIn("v3879 = v11 + waveLane;", dst)
        self.assertIn("v3879 < constants[90u][0] && v7 < constants[90u][1]", dst)

    def test_layout(self):
        # Tag every fragment element with its original bank, row and column.
        # Simulate the old row-major read and transposed LDS write for both
        # tiles, then compare the five values reaching each lane after remap.
        stores = re.findall(r"simdgroup_store\(acc(\d+)_(\d)(\d), mmaResult \+ (\d+), (\d+)\);", self.dst)
        slab = {}
        for store in stores:
            bank, row, col, start, stride = map(int, store)
            for y in range(8):
                for x in range(8):
                    slab[start + y*stride + x] = (bank, row+y, col+x)
        self.assertEqual(set(slab), set(range(256)))
        loads = re.findall(r"v(\d+) = half\(valid \? mmaResult\[(\d+) \* (\d+) \+ waveLane\] : 0.0f\);", self.dst)
        self.assertEqual(len(loads), 5)
        for tile in range(2):
            lds = {}
            for lane in range(32):
                for slot in range(8):
                    idx = lane + 32*slot
                    lds[(idx & 15)*16 + (idx >> 4)] = (tile*8, idx//16, idx%16)
            for lane in range(16):
                for load in loads:
                    var, row, stride = map(int, load)
                    channel, remainder = divmod(var - 3884, 5)
                    self.assertEqual(remainder, 0)
                    self.assertIn(channel, range(5))
                    self.assertEqual(slab[row*stride + 16*tile + lane], lds[16*lane + channel])


if __name__ == "__main__":
    unittest.main()
