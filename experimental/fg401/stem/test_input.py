"""Offline checks for FG 4.0.1 input kernels. Supply the reference work directory."""
import itertools
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stem import input as stem
from front.test_join import address_program


# Dispatch grid, MMA sites, then half-open byte ranges in scratch (read, write)
# and initializer. Row padding can lie inside the ranges.
CASES = {
    2: ((7, 96, 1), 16, (17388, 3347744), (5040368, 7037232), (0, 4224)),
    4: ((7, 96, 1), 72, (5032080, 7045520), (7451120, 9447984), (4224, 22784)),
    6: ((7, 96, 1), 72, (7442832, 9456272), (5040368, 7037232), (22784, 41344)),
    8: ((14, 96, 1), 8, (5040368, 7037232), (17400, 3347736), (41344, 45504)),
    10: ((7, 96, 1), 16, (17392, 3347748), (5040368, 7037232), (45568, 49792)),
    12: ((7, 96, 1), 72, (5032080, 7045520), (7451120, 9447984), (49792, 68352)),
    14: ((7, 96, 1), 72, (7442832, 9456272), (5040368, 7037232), (68352, 86912)),
    16: ((14, 96, 1), 8, (5040368, 7037232), (17412, 3347748), (86912, 91072)),
    20: ((4, 24, 6), 8, (5036796, 5261392), (5380544, 5832448), (91136, 116096)),
    22: ((4, 24, 6), 54, (5378400, 5834592), (5862080, 6313984), (116096, 282368)),
}


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name) / "loops"
        cls.folder.mkdir()
        (cls.folder / "3.metal").write_text("padding")
        stem.generate(work, cls.folder.parent)

    def generator(self, p):
        ir = (work / f"fg-shader-{p:03d}.bin.ll").read_text().rstrip("\0")
        return stem.ResidualGenerator(ir, p)

    def loops(self, p):
        return (self.folder / f"{p}.metal").read_text()

    def test_loops_and_bindings(self):
        self.assertEqual(set(stem.PINS), set(CASES))
        self.assertEqual(self.loops(3), "padding")
        for p, (_, mma, *_) in CASES.items():
            with self.subTest(pso=p):
                g = self.generator(p)
                prefix, blocks = stem.structured.split_blocks(g.generate())
                loops = self.loops(p)
                self.assertTrue(loops.startswith(prefix))
                self.assertIn(f"kernel void fg401_pass{p}_native(", prefix)
                self.assertIn("NumThreads=(32,1,1)", "\n".join(g.lines))
                self.assertIn("i32 0, i32 0, i32 0, i8 1", g.definitions["%2"])
                self.assertIn("%dx.types.ResBind zeroinitializer", g.definitions["%3"])
                self.assertIn("i32 1, i32 1, i32 0, i8 2", g.definitions["%4"])
                self.assertEqual(re.findall(r"\*(\w+) \[\[buffer\((\d+)\)\]\]", prefix),
                                 [("scratch", "0"), ("initializer", "1"), ("constants", "2")])
                self.assertEqual(set(re.findall(r"constants\[(\d+)u\]", loops)), {str(p // 2 + 1)})
                self.assertEqual(loops.count("simdgroup_multiply_accumulate("), mma)
                self.assertNotIn("switch (pc)", loops)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", loops)), blocks)
                for key, (body, predicate, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if body:
                        block += body + "\n"
                    self.assertIn(block + f"        {end}\n    }}", loops)
                    if len(targets) != 2:
                        continue
                    yes, no = targets
                    if key == 0 or "ldsStore[" in body:
                        self.assertIn(f"if (!{predicate}) {{\n    {{ // block {no}", loops)
                    elif " > 0.0f;" in body:
                        self.assertIn(f"if ({predicate}) {{\n    {{ // block {yes}", loops)
                        self.assertIn(f"}} else {{\n    {{ // block {no}", loops)
                        self.assertIn(" * as_type<float>(0x3e4ccccdu);", blocks[no][0])
                    elif " || " in body:
                        self.assertIn(f"if ({predicate}) {{\n    {{ // block {yes}", loops)
                    elif f"{predicate} = " in body and body.endswith(" == 2u;"):
                        self.assertIn(f"}} while (!{predicate});", loops)
                    else:
                        self.assertIn(f"if (!{predicate}) break;\n    {{ // block {yes}", loops)

    def test_lds_reuse(self):
        for p in (8, 16):
            loops = self.loops(p)
            self.assertIn("threadgroup uint ldsStore[256];", loops)
            self.assertIn("v997 = int(v9) > int(15u);", loops)
            tail = loops.split("// block 974\n")[1]
            stages = tail.split("simdgroup_barrier(mem_flags::mem_threadgroup);")
            self.assertEqual(len(stages), 8)
            for write, read in zip(stages[::2], stages[1::2], strict=True):
                self.assertEqual(write.count("ldsStore["), 8)
                self.assertNotIn(" = ldsStore[", write)
                self.assertEqual(read.count(" = ldsStore["), 6)
                self.assertLess(read.index("if (!v997) {"), read.index(" = ldsStore["))
                self.assertEqual(read.count("scratch["), 3)

    def test_addresses_and_write_collisions(self):
        for p, (grid, _, reads, writes, weights) in CASES.items():
            with self.subTest(pso=p):
                g = self.generator(p)
                msl = self.loops(p)
                loads = {"scratch": [], "initializer": []}
                stores = []
                for item in g.sequences.values():
                    if item["operation"] not in ("load", "store"):
                        continue
                    buf = g.resource(item["resource_handle"])
                    var = "v" + item["offset"][1:]
                    step, code = int(item["stride"]), item["type_code"]
                    if item["operation"] == "store":
                        self.assertEqual((buf, code, step), ("scratch", 0x94, 32))
                        stores.append(var)
                    else:
                        self.assertIn(code, (4, 0x94, 0xa6))
                        loads[buf].append((var, step * 15 + (64 if code == 0xa6 else 32)))
                if p in (8, 16):
                    self.assertFalse(stores)
                    stores = re.findall(r"scratch\[\(\((v\d+)\) >> 2\) \+ 0u\] =", msl)
                    self.assertEqual(len(stores), 4)
                    counters = ("v9", "unused")
                    inner = [(lane, 0) for lane in range(16)]
                    width = 12
                else:
                    self.assertEqual(len(stores), 1)
                    counters = {2: ("v1813", "v1818"), 10: ("v1829", "v1834"),
                                20: (), 22: ()}.get(p, ("v7298", "v7303"))
                    inner = list(itertools.product(range(2), repeat=2)) if counters else [(0, 0)]
                    width = 512
                targets = {v for part in loads.values() for v, _ in part} | set(stores)
                evaluate = address_program(msl, targets, counters)
                spans = {key: [2**32, 0] for key in loads}
                written = []
                for x, y, z in itertools.product(*map(range, grid)):
                    for t, k in inner:
                        values = evaluate(x, y, z, t, k)
                        written.extend(values[v] for v in stores)
                        if t or k:
                            continue
                        for key, part in loads.items():
                            low, high = spans[key]
                            spans[key] = [min(low, min(values[v] for v, _ in part)),
                                          max(high, max(values[v] + size for v, size in part))]
                written.sort()
                self.assertEqual(tuple(spans["scratch"]), reads)
                self.assertEqual(tuple(spans["initializer"]), weights)
                self.assertEqual((written[0], written[-1] + width), writes)
                self.assertTrue(all(b - a >= width for a, b in itertools.pairwise(written)))
                self.assertTrue(writes[1] <= reads[0] or reads[1] <= writes[0])
                if p in (8, 16):
                    # These passes share 36-byte pixels, preserving the first 12 bytes.
                    self.assertEqual({addr % 36 for addr in written}, {12 if p == 8 else 24})

    def test_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-002.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "2 DXIL"):
                stem.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("bad IR")
            with self.assertRaisesRegex(ValueError, "2 IR"):
                stem.generate(folder, folder / "out")
            for n, stage in ((1, "baseline"), (2, "loops")):
                pins = list(stem.PINS[22])
                pins[n] = "0" * 64
                with patch.dict(stem.PINS, {22: tuple(pins)}), self.assertRaisesRegex(ValueError, f"22 {stage}"):
                    stem.generate(work, folder / "out")
            self.assertFalse((folder / "out").exists())
        for p, targets in ((2, "1811u : 1812u"), (8, "1062u : 998u"), (20, "831u : 838u")):
            base = self.generator(p).generate()
            self.assertIn(targets, base)
            with self.assertRaisesRegex(ValueError, "unexpected edge"):
                stem.convert(p, base.replace(targets, " : ".join(reversed(targets.split(" : ")))))


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
