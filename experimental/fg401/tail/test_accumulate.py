"""Verify the direct-load accumulator rewrite against saved matrix sources."""
from pathlib import Path
import re
import unittest

if __package__:
    from . import accumulate
else:
    import accumulate


ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/matrix"
SHAPES = {154: (4, 18), 156: (6, 8), 188: (2, 18)}


def loops(src):
    bodies = re.findall(r"for \(uint k=0; k<16; k\+=8\) \{([^{}]*)\}", src)
    return [[line.strip() for line in body.strip().splitlines()] for body in bodies]


class AccumulateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p: (ROOT / f"{p}.metal").read_text() for p in SHAPES}
        cls.variants = {p: accumulate.convert(p, src) for p, src in cls.sources.items()}

    def test_schedule(self):
        for p, (count, steps) in SHAPES.items():
            with self.subTest(p=p):
                src, dst = self.sources[p], self.variants[p]
                # Derive the bank from the scalar reads, independently of ORDER.
                reads = re.findall(r"v\d+ = local_10\[(\d+)u\];", src)
                self.assertEqual(len(reads), count * steps * 8)
                expected = []
                for bank, body in zip(reads[::8], loops(src), strict=True):
                    expected.append([re.sub(r"\bc(\d\d)\b", rf"acc{bank}_\1", line)
                                     for line in body])
                self.assertEqual(loops(dst), expected)
                self.assertEqual(dst.count("simdgroup_multiply_accumulate("), count * steps * 4)
                self.assertEqual(dst.count("simdgroup_float8x8 "), count * 4)
                for bank in range(0, 8 * count, 8):
                    for row, col in ((0, 0), (0, 8), (8, 0), (8, 8)):
                        tile = f"acc{bank}_{row}{col}"
                        offset = row * 16 + col
                        load = f"simdgroup_load({tile}, mmaC + {offset}, 16);"
                        store = f"simdgroup_store({tile}, mmaResult + {offset}, 16);"
                        op = f"simdgroup_multiply_accumulate({tile},"
                        self.assertEqual(dst.count(load), 1)
                        self.assertEqual(dst.count(store), 1)
                        self.assertEqual(dst.count(op), steps)
                        self.assertLess(dst.index(load), dst.index(op))
                        self.assertGreater(dst.index(store), dst.rindex(op))

    def test_boundary_transfers(self):
        for p, (count, steps) in SHAPES.items():
            with self.subTest(p=p):
                src, dst = self.sources[p], self.variants[p]
                self.assertEqual(src.split("predecessor = 0u;")[1:], dst.split("predecessor = 0u;")[1:])
                self.assertEqual(dst.count("        mmaC["), 8 * count)
                self.assertEqual(dst.count(" = as_type<uint>(mmaResult["), 8 * count)
                for slot in range(count * 8):
                    read = rf"v\d+ = local_10\[{slot}u\];"
                    write = rf"local_10\[{slot}u\] = v\d+;"
                    self.assertEqual(re.findall(read, dst), re.findall(read, src)[:1])
                    stores = re.findall(write, src)
                    self.assertEqual(len(stores), 1 + steps)
                    self.assertEqual(re.findall(write, dst), [stores[0], stores[-1]])

    def test_shared_memory_fences(self):
        events = {
            "mmaC[": "W", ", mmaC +": "L", ", mmaResult +": "S",
            "as_type<uint>(mmaResult[": "R", "simdgroup_barrier(": "|",
        }
        for p, (count, _) in SHAPES.items():
            with self.subTest(p=p):
                block = self.variants[p].split("// block 0", 1)[1].split("predecessor = 0u;", 1)[0]
                trace = "".join(symbol for line in block.splitlines()
                                for marker, symbol in events.items() if marker in line)
                # Publish each tile exchange and finish reading before reuse.
                # The last mmaC load has no subsequent overwrite.
                inputs = "|".join(["W" * 8 + "|" + "L" * 4] * count)
                outputs = ("S" * 4 + "|" + "R" * 8 + "|") * count
                self.assertEqual(trace, inputs + outputs)

    def test_reject_other_sources(self):
        self.assertEqual(set(accumulate.PASSES), set(SHAPES))
        for p, src in self.sources.items():
            with self.subTest(p=p):
                for bad in ("", src + " ", src.replace("true);", "false);", 1), self.variants[p]):
                    with self.assertRaises(ValueError):
                        accumulate.convert(p, bad)
        with self.assertRaises(ValueError):
            accumulate.convert(158, self.sources[154])
        with self.assertRaises(ValueError):
            accumulate.convert(156, self.sources[154])


if __name__ == "__main__":
    unittest.main()
