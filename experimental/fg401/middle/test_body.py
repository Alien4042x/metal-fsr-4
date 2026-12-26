"""Offline checks for middle residual kernels. Pass the original DXIL work directory."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

if __package__:
    from . import body
else:
    import body


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dest = Path(tmp.name)
        body.generate(work, cls.dest)

    def loops(self, index):
        return (self.dest / "loops" / f"{index}.metal").read_text()

    def baseline(self, index):
        ir = (work / f"fg-shader-{index}.bin.ll").read_text().rstrip("\0")
        return body.ResidualGenerator(ir, index).generate()

    def test_blocks(self):
        for index in range(121, 143, 3):
            with self.subTest(index=index):
                prefix, blocks = body.structured.split_blocks(self.baseline(index))
                source = self.loops(index)
                self.assertEqual(len(blocks), 17)
                self.assertTrue(source.startswith(prefix))
                self.assertNotIn("switch (pc)", source)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", source)), blocks.keys())
                for key, (code, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if code:
                        block += code + "\n"
                    self.assertIn(block + f"        {end}\n    }}", source)
                self.assertEqual(re.findall(r"^    (?:if|\} while) \((!?v\d+)\)", source, re.M),
                                 ["!v5530", "!v5660", "v5737", "v5809", "!v5815", "!v6017"])
                self.assertIn("v5737 = v5736 > 0.0f;", source)
                self.assertIn("v6017 = v6016 == 2u;", source)

    def test_bindings_and_tiles(self):
        for tile, index in enumerate(range(121, 143, 3)):
            with self.subTest(index=index):
                source = self.loops(index)
                self.assertIn(f"kernel void fg401_pass{index}_native(", source)
                self.assertEqual(re.findall(r"\[\[buffer\((\d+)\)\]\]", source), ["0", "1", "2"])
                entry, rest = source.split("// block 5468\n")
                self.assertIn("v8 = gid.z;", entry)
                self.assertEqual(entry.count("simdgroup_multiply_accumulate("), 54)
                self.assertEqual(entry.count("simdgroup_barrier("), 162)
                self.assertNotIn("simdgroup_multiply_accumulate(", rest)
                self.assertEqual(rest.count("atomic_compare_exchange_weak_explicit("), 8)
                read, write = (6150320, 7073840) if tile % 2 == 0 else (7073840, 6150320)
                self.assertIn("v5475 = 307840u * v12 + v5474;", rest)
                self.assertIn(f"v5476 = v5475 + {read}u;", rest)
                self.assertIn(f"v5910 = v5475 + {write}u;", rest)
                self.assertIn(f"v5803 = constants[{59+tile}u][0];", rest)
                self.assertIn(f"v5804 = constants[{59+tile}u][1];", rest)

    def test_bad_edge(self):
        base = self.baseline(121)
        for old, new in (("5532u : 5531u", "5531u : 5532u"),
                         ("5746u : 5754u", "5754u : 5746u"),
                         ("5467u : 5468u", "5468u : 5467u"),
                         ("case 5909u", "case 5816u"),
                         ("case 5909u", "case 9999u")):
            with self.subTest(old=old, new=new):
                self.assertIn(old, base)
                with self.assertRaises(ValueError):
                    body.convert(121, base.replace(old, new))

    def test_bad_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-121.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "121 DXIL"):
                body.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("wrong IR")
            with self.assertRaisesRegex(ValueError, "121 IR"):
                body.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
