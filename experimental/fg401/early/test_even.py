"""Offline checks for PSO 92..106. Pass the reference translation's work directory."""
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from early import even


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dest = Path(tmp.name)
        cls.folder = cls.dest / "loops"
        cls.folder.mkdir()
        (cls.folder / "91.metal").write_text("padding")
        even.generate(work, cls.dest)

    def generator(self, index):
        ir = (work / f"fg-shader-{index:03d}.bin.ll").read_text().rstrip("\0")
        return even.ResidualGenerator(ir, index)

    def test_blocks_and_activation(self):
        self.assertEqual((self.folder / "91.metal").read_text(), "padding")
        self.assertEqual(set(even.PINS), set(range(92, 107, 2)))
        for index in even.PINS:
            with self.subTest(index=index):
                prefix, blocks = even.structured.split_blocks(self.generator(index).generate())
                loops = (self.folder / f"{index}.metal").read_text()
                self.assertTrue(loops.startswith(prefix))
                self.assertNotIn("switch (pc)", loops)
                self.assertEqual(len(blocks), 17)  # entry plus 16 labeled blocks
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", loops)), blocks)
                for key, (body, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if body:
                        block += body + "\n"
                    self.assertIn(block + f"        {end}\n    }}", loops)
                self.assertEqual(loops.count("while (true) {"), 3)
                for predicate in ("v10876", "v11006", "v11161"):
                    self.assertIn(f"if (!{predicate}) break;", loops)
                self.assertIn("v10965 = v10964 + v10953;", loops)
                self.assertIn("bool v11083;", prefix)
                self.assertIn("v11083 = v11082 > 0.0f;", loops)
                self.assertIn("if (v11083) {\n    { // block 11092", loops)
                self.assertIn("} else {\n    { // block 11100", loops)
                self.assertIn("v11108 = v11107 * as_type<float>(0x3e4ccccdu);", loops)
                self.assertIn("v11110 = (predecessor == 11092u ? v11099 : v11108);", loops)
                self.assertIn("if (v11155) {\n    { // block 11156", loops)
                self.assertIn("v11363 = v11362 == 2u;", loops)
                self.assertIn("} while (!v11363);", loops)

    def test_wave_and_resources(self):
        for layer, index in enumerate(range(92, 107, 2)):
            with self.subTest(index=index):
                g = self.generator(index)
                ir = "\n".join(g.lines)
                loops = (self.folder / f"{index}.metal").read_text()
                self.assertIn("NumThreads=(32,1,1)", ir)
                self.assertIn("!14 = !{i32 32, i32 1, i32 1}", ir)
                self.assertIn("%dx.types.ResBind { i32 0, i32 0, i32 0, i8 1 }", g.definitions["%2"])
                self.assertIn("%dx.types.ResBind zeroinitializer", g.definitions["%3"])
                self.assertIn("%dx.types.ResBind { i32 1, i32 1, i32 0, i8 2 }", g.definitions["%4"])
                self.assertIn("i32 13, i32 1472", g.definitions["%5"])
                self.assertIn(f"kernel void fg401_pass{index}_native(", loops)
                self.assertEqual(re.findall(r"\*(\w+) \[\[buffer\((\d+)\)\]\]", loops),
                                 [("scratch", "0"), ("initializer", "1"), ("constants", "2")])
                self.assertIn("uint waveLane = tid & 31u;", loops)
                self.assertIn("v8 = gid.z;", loops)
                self.assertIn("v14 = v8 << 6u;", loops)
                self.assertIn("v12 = v8 & 268435455u;", loops)
                # Each plane has 130x74 padded pixels of 16 half channels.
                # Six planes of 3x3 filters for two tiles make 108 full-wave MMAs.
                entry, after = loops.split("// block 10814")
                self.assertEqual(entry.count("simdgroup_multiply_accumulate("), 108)
                self.assertEqual(entry.count("simdgroup_barrier("), 3 * 108)
                self.assertNotIn("simdgroup_", after)
                groups = list(g.sequences.values())
                self.assertEqual(len(groups), 343)
                for i in range(108):
                    pixel, weight, mma = groups[4 + 3*i:7 + 3*i]
                    self.assertEqual([s["operation"] for s in (pixel, weight, mma)], ["load", "load", "matmul"])
                    self.assertEqual((g.resource(pixel["resource_handle"]), pixel["type_code"], pixel["stride"]),
                                     ("scratch", 0x94, "32"))
                    self.assertEqual((g.resource(weight["resource_handle"]), weight["type_code"], weight["stride"]),
                                     ("initializer", 0x04, "32"))
                    self.assertEqual(mma["matrix_opcode"], 5)
                    # Matrix A is the filter. Matrix B is the transposed pixel tile.
                    args = [c[arg] for c in mma["calls"][:8] for arg in ("arg0", "arg1")]
                    self.assertEqual(args, [c["result"] for s in (weight, pixel) for c in s["calls"] if c["phase"] == 2])
                src = 10971824 if layer == 0 else (7355696 if layer % 2 else 9202736)
                dst = 9202736 if layer % 2 else 7355696
                self.assertIn(f"v15 = v14 + {8756992 + layer * 166272}u;", entry)
                self.assertIn(f"v157 = v156 + {8591104 + layer * 166272}u;", entry)
                self.assertIn(f"v10822 = v10821 + {src}u;", after)
                self.assertIn(f"v11256 = v10821 + {dst}u;", after)
                self.assertIn("v10820 = 4160u * v731 + v10819;", after)
                self.assertIn("v10821 = 307840u * v12 + v10820;", after)
                self.assertEqual(re.findall(r"constants\[(\d+)u\]", after), [str(44 + layer)] * 2)
                self.assertEqual(after.count("atomic_compare_exchange_weak_explicit("), 8)

    def test_reject_bad_control_flow(self):
        base = self.generator(92).generate()
        for targets in ("10878u : 10877u", "11092u : 11100u", "11156u : 11255u", "10813u : 10814u"):
            self.assertIn(targets, base)
            with self.assertRaisesRegex(ValueError, "unexpected edge"):
                even.convert(92, base.replace(targets, " : ".join(reversed(targets.split(" : ")))))
        with self.assertRaisesRegex(ValueError, "unsupported scalar instruction"):
            self.generator(92)._emit_scalar(1, "%11083 = fcmp fast olt float %11082, 0.000000e+00")

    def test_reject_bad_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-092.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "92 DXIL"):
                even.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("wrong IR")
            with self.assertRaisesRegex(ValueError, "92 IR"):
                even.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
