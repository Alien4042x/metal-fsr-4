"""Offline checks with the original DXIL and IR from the reference work directory."""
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

    def test_blocks(self):
        for index in range(168, 177, 2):
            with self.subTest(index=index):
                base = (self.dest / "base" / f"{index}.metal").read_text()
                loops = (self.dest / "loops" / f"{index}.metal").read_text()
                prefix, blocks = even.structured.split_blocks(base)
                self.assertIn(f"kernel void fg401_pass{index}_native(", prefix)
                self.assertTrue(loops.startswith(prefix))
                self.assertNotIn("switch (pc)", loops)
                self.assertEqual(len(blocks), 56 if index == 176 else 30)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", loops)), blocks.keys())
                for key, (body, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if body:
                        block += body + "\n"
                    self.assertIn(block + f"        {end}\n    }}", loops)
                for token in ("simdgroup_multiply_accumulate(", "simdgroup_barrier(", "atomic_compare_exchange_"):
                    self.assertGreater(base.count(token), 0)
                    self.assertEqual(base.count(token), loops.count(token))

    def test_reject_bad_control_flow(self):
        base = (self.dest / "base/168.metal").read_text()
        for before, after in (
            ("21u : 18u", "18u : 21u"),
            ("9516u : 9591u", "9591u : 9516u"),
            ("pc = 9517u;", "pc = 9516u;"),
            ("case 9333u", "case 9402u"),
            ("case 9333u", "case 9999u"),
            ("case 9333u: {\n        running = false; break;\n      }\n      ", ""),
        ):
            with self.subTest(before=before, after=after):
                self.assertIn(before, base)
                with self.assertRaises(ValueError):
                    even.convert(base.replace(before, after))

    def test_wrong_input(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-168.bin"
            dxil = (work / path.name).read_bytes()
            path.write_bytes(bytes([dxil[0] ^ 1]) + dxil[1:])
            with self.assertRaisesRegex(ValueError, "168 DXIL"):
                even.generate(folder, folder / "out")
            path.write_bytes(dxil)
            path.with_suffix(".bin.ll").write_text("bad IR")
            with self.assertRaisesRegex(ValueError, "168 IR"):
                even.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
