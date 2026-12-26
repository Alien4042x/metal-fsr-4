"""Offline tail generation checks. Supply the reference translation's work directory."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

import even


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dest = Path(tmp.name)
        even.generate(work, cls.dest)

    def loops(self, index):
        return (self.dest / "loops" / f"{index}.metal").read_text()

    def baseline(self, index):
        ir = (work / f"fg-shader-{index}.bin.ll").read_text().rstrip("\0")
        return even.TailGenerator(ir, index).generate()

    def test_blocks(self):
        counts = {154: 13, 156: 10, 166: 10, 168: 30, 170: 30, 172: 30, 174: 30, 176: 56, 186: 23, 188: 10}
        for index in range(154, 189, 2):
            with self.subTest(index=index):
                prefix, blocks = even.structured.split_blocks(self.baseline(index))
                loops = self.loops(index)
                self.assertIn(f"kernel void fg401_pass{index}_native(", prefix)
                self.assertTrue(loops.startswith(prefix))
                self.assertNotIn("switch (pc)", loops)
                self.assertEqual(len(blocks), counts.get(index, 26))
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", loops)), blocks.keys())
                for key, (body, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if body:
                        block += body + "\n"
                    self.assertIn(block + f"        {end}\n    }}", loops)
                self.assertEqual(loops.count(" = gid.z;"), 1)
                self.assertEqual("threadgroup uint ldsStore[256];" in loops, index == 188)

    def test_first_pass(self):
        source = self.loops(154)
        for token in ("v8 = gid.z;", "v12 = v8 << 5u;", "v14 = v8 << 7u;"):
            self.assertIn(token, source)
        entry, rest = source.split("// block 7282\n")
        self.assertEqual(entry.count("simdgroup_multiply_accumulate("), 72)
        self.assertEqual(entry.count("simdgroup_barrier("), 216)
        self.assertNotIn("simdgroup_multiply_accumulate(", rest)
        self.assertEqual(re.findall(r"^    (?:if|\} while) \((!?v\d+)\)", rest, re.M),
                         ["!v7293", "v7417", "!v7423", "!v7632", "!v7286"])

    def test_final_passes(self):
        a, b = self.loops(186), self.loops(188)
        for source in (a, b):
            self.assertIn("v8 = gid.z;", source)
            self.assertIn(" = v8 << 6u;", source)
        self.assertIn("v10 = v8 & 268435455u;", a)
        self.assertIn("if (!v11) {\n    { // block 12", a)
        self.assertIn("v12 = v8 << 4u;", b)
        # All 32 lanes must finish eight cooperative stores before the
        # conditional LDS reads executed by the first 16 lanes.
        section = b.split("// block 3798\n")[1].split("// block 3973\n")[0]
        stores, reads = section.split("simdgroup_barrier(mem_flags::mem_threadgroup);")
        self.assertEqual(stores.count("ldsStore["), 8)
        self.assertEqual(reads.count(" = ldsStore["), 5)
        self.assertLess(reads.index("if (!v3877) {"), reads.index(" = ldsStore["))
        self.assertIn("} while (!v3975);", b)

    def test_reject_bad_control_flow(self):
        for index, before, after in (
            (154, "7294u : 7407u", "7407u : 7294u"),
            (154, "7284u : 7287u", "7287u : 7284u"),
            (156, "5053u : 5054u", "5054u : 5053u"),
            (158, "20u : 17u", "17u : 20u"),
            (160, "case 4308u", "case 4270u"),
            (166, "case 9827u", "case 9900u"),
            (186, "1100u : 12u", "12u : 1100u"),
            (188, "3973u : 3878u", "3878u : 3973u"),
        ):
            with self.subTest(index=index):
                base = self.baseline(index)
                self.assertIn(before, base)
                with self.assertRaises(ValueError):
                    even.convert(index, base.replace(before, after))

    def test_reject_bad_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-154.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "154 DXIL"):
                even.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("wrong IR")
            with self.assertRaisesRegex(ValueError, "154 IR"):
                even.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
