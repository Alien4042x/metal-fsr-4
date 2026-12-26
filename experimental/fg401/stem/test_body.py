"""Offline matrix checks for PSOs 24..52. Pass the original DXIL work directory."""
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import body
else:
    import body


PASSES = (24, *range(26, 48, 3), 50, 52)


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
        self.assertCountEqual(body.PINS, PASSES)
        self.assertCountEqual((self.dest / "loops").iterdir(),
                              [self.dest / "loops" / f"{p}.metal" for p in PASSES])
        expected = {24: (12, 24), 50: (47, 48), 52: (30, 24)}
        for slot, index in enumerate(PASSES, 13):
            with self.subTest(index=index):
                prefix, blocks = body.structured.split_blocks(self.baseline(index))
                source = self.loops(index)
                count, mma = expected.get(index, (19, 9))
                self.assertEqual(len(blocks), count)
                self.assertIn(f"kernel void fg401_pass{index}_native(", prefix)
                self.assertEqual(re.findall(r"\[\[buffer\((\d+)\)\]\]", prefix), ["0", "1", "2"])
                self.assertTrue(source.startswith(prefix))
                self.assertNotIn("switch (pc)", source)
                self.assertEqual(source.count("simdgroup_multiply_accumulate("), mma)
                self.assertEqual(source.count(f" = constants[{slot}u][0];"), 4 if index >= 50 else 1)
                self.assertEqual(source.count(f" = constants[{slot}u][1];"), 4 if index >= 50 else 1)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", source)), blocks.keys())
                for key, (code, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if code:
                        block += code + "\n"
                    self.assertIn(block + f"        {end}\n    }}", source)

    def test_predicates(self):
        expected = {
            24: "!v2283 v2296 v2353 !v2367",
            50: ("!v13 !v3740 v3753 v4189 !v3812 !v3853 v3866 v4255 !v3925 "
                 "!v3966 v3979 v4318 !v4038 !v4079 v4092 v4381 !v4151"),
            52: "!v13 v1978 !v1993 !v2169 v2311 !v2034 !v2169 v2478 !v2075 !v2169 v2644 !v2116 !v2169",
        }
        for index in PASSES:
            with self.subTest(index=index):
                branches = re.findall(r"^    (?:if|\} while) \((!?v\d+)\)", self.loops(index), re.M)
                self.assertEqual(branches, expected.get(index, "v894 v964 !v1308 !v1374 v1387 v1442 !v1456").split())

    def test_four_waves(self):
        for tile, index in enumerate(range(26, 48, 3)):
            with self.subTest(index=index):
                source = self.loops(index)
                self.assertIn("uint waveZ [[simdgroup_index_in_threadgroup]]", source)
                self.assertIn("uint waveLane [[thread_index_in_simdgroup]]", source)
                for name in ("mmaA", "mmaB", "mmaC", "mmaResult"):
                    self.assertIn(f"{name}Storage[1024];", source)
                    self.assertIn(f"*{name} = {name}Storage + 256u * waveZ;", source)
                before, after = source.split("threadgroup_barrier(mem_flags::mem_threadgroup);")
                self.assertIn("threadgroup uint ldsStore[1024];", before)
                self.assertIn("v8 = waveZ;", before)
                self.assertIn("v9 = v8 * 48u;", before)
                self.assertIn("v38 = (predecessor == 29u ? v893 : 0u);", before)
                self.assertIn("v893 = v38 + 16u;", before)
                self.assertIn("v894 = v893 < 48u;", before)
                self.assertIn("} while (v894);", before)
                self.assertIn("v897 = waveLane;", before)
                self.assertIn("v898 = v8 << 8u;", before)
                self.assertIn("v964 = v8 == 0u;", after)
                self.assertLess(after.index("if (v964) {"), after.index(" = ldsStore["))
                self.assertEqual(before.count("ldsStore[v898 +"), 8)
                self.assertEqual(after.count(" = ldsStore["), 32)
                for slot in range(8):
                    self.assertIn(f"ldsStore[v898 + {32*slot}u + waveLane] =", before)
                    for base in (0, 256, 512, 768):
                        self.assertIn(f" = ldsStore[{base} + {32*slot}u + waveLane];", after)
                read, write = (5032080, 5293200) if tile % 2 == 0 else (5293200, 5032080)
                self.assertIn(f"v44 = v43 + {read}u;", before)
                self.assertIn(f"v1246 = v1245 + {read}u;", after)
                self.assertIn(f"v1496 = v1495 + {write}u;", after)
                self.assertEqual(after.count("atomic_compare_exchange_weak_explicit("), 8)

    def test_transpose(self):
        source = self.loops(52)
        self.assertIn("threadgroup uint ldsStore[256];", source)
        self.assertIn("v2169 = int(v9) > int(15u);", source)
        tail = source.split("// block 2146\n")[1]
        phases = tail.split("simdgroup_barrier(mem_flags::mem_threadgroup);")
        self.assertEqual(len(phases), 8)
        for write, read in zip(phases[::2], phases[1::2], strict=True):
            self.assertEqual(write.count("ldsStore["), 8)
            self.assertNotIn(" = ldsStore[", write)
            self.assertIn("if (!v2169) {", read)
            self.assertEqual(read.count(" = ldsStore["), 13)
            self.assertEqual(read.count("        scratch["), 8)

    def test_bad_edge(self):
        for index, old, new in ((24, "2298u : 2305u", "2305u : 2298u"),
                                (26, "29u : 895u", "895u : 29u"),
                                (47, "965u : 1538u", "1538u : 965u"),
                                (50, "3763u : 3755u", "3755u : 3763u"),
                                (52, "1980u : 2670u", "2670u : 1980u"),
                                (52, "case 2647u", "case 2170u")):
            with self.subTest(index=index, old=old):
                base = self.baseline(index)
                self.assertIn(old, base)
                with self.assertRaises(ValueError):
                    body.convert(index, base.replace(old, new))

    def test_wrong_input(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-024.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "24 DXIL"):
                body.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("wrong IR")
            with self.assertRaisesRegex(ValueError, "24 IR"):
                body.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())

    def test_bad_pin_leaves_no_partial_output(self):
        for slot, label in ((1, "baseline"), (2, "loops")):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as name:
                pins = list(body.PINS[52])
                pins[slot] = "0" * 64
                with patch.dict(body.PINS, {52: tuple(pins)}):
                    with self.assertRaisesRegex(ValueError, f"52 {label}"):
                        body.generate(work, Path(name))
                self.assertFalse((Path(name) / "loops").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
