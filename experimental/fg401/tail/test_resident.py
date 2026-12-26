"""Offline checks for the PSO 154 matrix rewrite. Pass the tail output directory."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

if __package__:
    from . import resident
else:
    import resident


root = Path(__file__).resolve().parents[3] / ".local/fg401/tail"


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dest = Path(tmp.name)
        (cls.dest / "loops").mkdir()
        cls.base = (root / "loops/154.metal").read_text()
        (cls.dest / "loops/154.metal").write_text(cls.base)
        resident.generate(cls.dest)
        cls.variant = (cls.dest / "resident/154.metal").read_text()

    def test_schedule(self):
        # Recover each bank from the original shader's first local read,
        # independently of the optimizer's hard-coded interleave.
        banks = re.findall(r"^        v\d+ = local_10\[(\d+)u\];$", self.base, re.M)
        self.assertEqual(len(banks), 72 * 8)
        pattern = r"simdgroup_multiply_accumulate\((\w+), (\w+), (\w+), (\w+)\);"
        calls = re.findall(pattern, self.variant)
        expected = []
        for bank in banks[::8]:
            for row in (0, 8):
                for col in (0, 8):
                    tile = f"acc{bank}_{row}_{col}"
                    expected.append((tile, f"a{row}", f"b{col}", tile))
        self.assertEqual(calls, expected)
        self.assertEqual(self.variant.count("for (uint k = 0u; k < 16u; k += 8u)"), 72)
        for offset in (0, 8):
            self.assertEqual(self.variant.count(f"simdgroup_load(a{offset}, mmaA + {offset*16} + k, 16);"), 72)
            self.assertEqual(self.variant.count(f"simdgroup_load(b{offset}, mmaB + k * 16u + {offset}, 16);"), 72)
        for tile in {item[0] for item in expected}:
            _, row, col = tile.split("_")
            position = int(row) * 16 + int(col)
            load = f"simdgroup_load({tile}, mmaC + {position}, 16);"
            store = f"simdgroup_store({tile}, mmaResult + {position}, 16);"
            op = f"simdgroup_multiply_accumulate({tile},"
            self.assertEqual(self.variant.count(load), 1)
            self.assertEqual(self.variant.count(store), 1)
            self.assertLess(self.variant.index(load), self.variant.index(op))
            self.assertGreater(self.variant.index(store), self.variant.rindex(op))

    def test_transfer_boundaries(self):
        before, after = self.base, self.variant
        for marker in ("mmaA[", "mmaB[", "initializer[", "scratch["):
            original = [s for s in before.splitlines() if marker in s]
            self.assertTrue(original)
            self.assertEqual(original, [s for s in after.splitlines() if marker in s])
        self.assertEqual(before.split("// block 0")[0], after.split("// block 0")[0])
        self.assertEqual(before.split("predecessor = 0u;")[1], after.split("predecessor = 0u;")[1])
        self.assertEqual(after.count("simdgroup_float8x8 "), 16)
        self.assertEqual(after.count("simdgroup_barrier("), 148)
        self.assertEqual(after.count("        mmaC["), 32)
        self.assertEqual(after.count(" = as_type<uint>(mmaResult["), 32)
        # Each bank's lane values come from the first stage and go back to
        # the same local slots only after the last stage.
        for slot in range(32):
            for pattern, endpoint in ((rf"v\d+ = local_10\[{slot}u\];", 0),
                                      (rf"local_10\[{slot}u\] = v\d+;", -1)):
                self.assertIn(re.findall(pattern, before)[endpoint], after)

    def test_invalid_source(self):
        for old, new in (("local_10[0u] = v333;", "local_10[8u] = v333;"),
                         ("v298 = local_10[0u];", "v298 = local_10[8u];"),
                         ("v348 = v11 | 15u;", "v348 = v333 | 15u;"),
                         ("v348 = v11 | 15u;", "v348 = local_10[0u];"),
                         ("matrixK += 8u", "matrixK += 4u"),
                         (resident.BARRIER, "")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                resident.convert(self.base.replace(old, new, 1))

    def test_pins(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            with self.assertRaises(FileNotFoundError):
                resident.generate(folder)
            (folder / "loops").mkdir()
            (folder / "resident").mkdir()
            source = folder / "loops/154.metal"
            target = folder / "resident/154.metal"
            source.write_text(self.base + " ")
            target.write_text(self.variant)
            with self.assertRaises(ValueError):
                resident.generate(folder)
            self.assertEqual(target.read_text(), self.variant)
            source.write_text(self.base)
            self.assertEqual(resident.verify(folder), {154: resident.PIN})
            target.write_text(self.variant + " ")
            with self.assertRaises(ValueError):
                resident.verify(folder)


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        root = Path(sys.argv.pop(1))
    unittest.main()
