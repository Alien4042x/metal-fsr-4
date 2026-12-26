"""Offline checks for PSOs 57..81. Pass the original disassembly work directory."""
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
        ir = (work / f"fg-shader-{index:03d}.bin.ll").read_text().rstrip("\0")
        return body.baseline(index, ir)

    def test_blocks(self):
        expected = {57: (16, 64), 59: (16, 288), 61: (12, 16), 79: (47, 32), 81: (30, 16)}
        for index in range(57, 82, 2):
            with self.subTest(index=index):
                prefix, blocks = body.structured.split_blocks(self.baseline(index))
                source = self.loops(index)
                count, mma = expected.get(index, (23, 18))
                self.assertEqual(len(blocks), count)
                self.assertIn(f"kernel void fg401_pass{index}_native(", prefix)
                self.assertEqual(re.findall(r"\[\[buffer\((\d+)\)\]\]", prefix), ["0", "1", "2"])
                self.assertTrue(source.startswith(prefix))
                self.assertEqual(source.count("simdgroup_multiply_accumulate("), mma)
                self.assertNotIn("switch (pc)", source)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", source)), blocks.keys())
                for key, (code, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if code:
                        block += code + "\n"
                    self.assertIn(block + f"        {end}\n    }}", source)

    def test_two_waves(self):
        for index in range(63, 78, 2):
            with self.subTest(index=index):
                source = self.loops(index)
                self.assertIn("uint waveZ [[simdgroup_index_in_threadgroup]]", source)
                self.assertIn("uint waveLane [[thread_index_in_simdgroup]]", source)
                self.assertIn("v8 = waveZ;", source)
                self.assertIn("v1893 = waveLane;", source)
                for tile in ("mmaA", "mmaB", "mmaC", "mmaResult"):
                    self.assertIn(f"{tile}Storage[512];", source)
                    self.assertIn(f"*{tile} = {tile}Storage + 256u * waveZ;", source)
                before, after = source.split("threadgroup_barrier(mem_flags::mem_threadgroup);")
                self.assertIn("threadgroup uint ldsStore[1024];", before)
                self.assertIn("v2063 = v8 << 1u;", before)
                self.assertIn("v2064 = v1998 + v2063;", before)
                self.assertIn("v2065 = v2064 << 8u;", before)
                self.assertIn("} while (v1890);", before)
                self.assertIn("} while (!v2081);", before)
                self.assertIn("v1996 = v8 == 0u;", after)
                self.assertLess(after.index("if (v1996) {"), after.index(" = ldsStore["))
                self.assertEqual(before.count("ldsStore[v2065 +"), 8)
                self.assertEqual(after.count(" = ldsStore["), 32)
                for slot in range(8):
                    self.assertIn(f"ldsStore[v2065 + {32*slot}u + waveLane] =", before)
                    for base in (0, 256, 512, 768):
                        self.assertIn(f" = ldsStore[{base} + {32*slot}u + waveLane];", after)

    def test_transpose(self):
        source = self.loops(81)
        self.assertIn("threadgroup uint ldsStore[256];", source)
        tail = source.split("// block 1560\n")[1]
        phases = tail.split("simdgroup_barrier(mem_flags::mem_threadgroup);")
        self.assertEqual(len(phases), 8)
        for write, read in zip(phases[::2], phases[1::2], strict=True):
            self.assertEqual(write.count("ldsStore["), 8)
            self.assertNotIn(" = ldsStore[", write)
            self.assertIn("if (!v1583) {", read)
            self.assertEqual(read.count(" = ldsStore["), 13)
            self.assertEqual(read.count("        scratch["), 8)

    def test_bad_edge(self):
        for index, old, new in ((57, "6731u : 6732u", "6732u : 6731u"),
                                (61, "1562u : 1569u", "1569u : 1562u"),
                                (63, "2082u : 3014u", "3014u : 2082u"),
                                (77, "case 1997u", "case 1998u"),
                                (79, "2591u : 2583u", "2583u : 2591u"),
                                (81, "1394u : 2084u", "2084u : 1394u")):
            with self.subTest(index=index):
                base = self.baseline(index)
                self.assertIn(old, base)
                with self.assertRaises(ValueError):
                    body.convert(index, base.replace(old, new))

    def test_wrong_input(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-057.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "57 DXIL"):
                body.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("wrong IR")
            with self.assertRaisesRegex(ValueError, "57 IR"):
                body.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
