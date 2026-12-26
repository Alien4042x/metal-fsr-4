"""Offline checks for FG 4.0.1 scale transitions. Supply the reference work directory."""
import itertools
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from middle import join
from front.test_join import address_program


# Grid, tensor slot, MMA count, and half-open byte spans in scratch, output and weights.
CASES = {
    108: ((7, 48, 3), 52, 24, (9206928, 10945232), (11058064, 14260304), (9921280, 9958336)),
    110: ((14, 96, 1), 53, 12, (11058064, 14260304), (14681360, 17641680), (9958400, 9964608)),
    115: ((7, 96, 1), 56, 32, (19169776, 25090416), (6166896, 7749872), (9964672, 9972992)),
    117: ((7, 96, 1), 57, 72, (6150320, 7766448), (8577648, 10160624), (9972992, 9991552)),
    119: ((4, 48, 1), 58, 48, (8577648, 10162672), (6154512, 6969808), (9991552, 10004032)),
    145: ((7, 48, 2), 67, 12, (6154512, 6969296), (7090416, 8673392), (10337920, 10350336)),
    147: ((14, 96, 1), 68, 8, (7090416, 8673392), (9500048, 12460368), (10350336, 10354496)),
}


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name) / "loops"
        cls.folder.mkdir()
        (cls.folder / "109.metal").write_text("padding")
        join.generate(work, cls.folder.parent)

    def generator(self, index):
        ir = (work / f"fg-shader-{index}.bin.ll").read_text().rstrip("\0")
        return join.ResidualGenerator(ir, index)

    def test_loops_and_bindings(self):
        self.assertEqual(set(join.PINS), set(CASES))
        self.assertEqual((self.folder / "109.metal").read_text(), "padding")
        for p, (_, tensor, mma, *_) in CASES.items():
            with self.subTest(pso=p):
                g = self.generator(p)
                prefix, blocks = join.structured.split_blocks(g.generate())
                loops = (self.folder / f"{p}.metal").read_text()
                self.assertTrue(loops.startswith(prefix))
                self.assertIn(f"kernel void fg401_pass{p}_native(", prefix)
                self.assertIn("NumThreads=(32,1,1)", "\n".join(g.lines))
                self.assertIn("i32 0, i32 0, i32 0, i8 1", g.definitions["%2"])
                self.assertIn("%dx.types.ResBind zeroinitializer", g.definitions["%3"])
                self.assertIn("i32 1, i32 1, i32 0, i8 2", g.definitions["%4"])
                self.assertIn("i32 13, i32 1472", "\n".join(g.lines))
                self.assertEqual(re.findall(r"\*(\w+) \[\[buffer\((\d+)\)\]\]", prefix),
                                 [("scratch", "0"), ("initializer", "1"), ("constants", "2")])
                self.assertEqual(set(re.findall(r"constants\[(\d+)u\]", loops)), {str(tensor)})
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
                    elif " == 2u;" in body or " == 3u;" in body:
                        self.assertIn(f"}} while (!{predicate});", loops)
                    elif re.search(rf"{predicate} = v\d+ < v\d+;", body):
                        self.assertIn(f"if (!{predicate}) break;\n    {{ // block {yes}", loops)
                    else:
                        self.assertIn(f"if ({predicate}) {{\n    {{ // block {yes}", loops)

    def test_lds_reuse(self):
        barrier = "simdgroup_barrier(mem_flags::mem_threadgroup);"
        for p, guard in ((110, "v1290"), (147, "v998")):
            loops = (self.folder / f"{p}.metal").read_text()
            self.assertIn("threadgroup uint ldsStore[256];", loops)
            self.assertIn(f"{guard} = int(v9) > int(15u);", loops)
            # Four cooperative stores and three reconvergences before re-use.
            stages = loops.split(barrier)[3 * CASES[p][2]:]
            self.assertEqual(len(stages), 8)
            for write, read in zip(stages[::2], stages[1::2], strict=True):
                self.assertEqual(write.count("ldsStore["), 8)
                self.assertNotIn(" = ldsStore[", write)
                self.assertEqual(read.count(" = ldsStore["), 13)
                self.assertEqual(read.count("scratch["), 8)
                self.assertLess(read.index(f"if (!{guard}) {{"), read.index(" = ldsStore["))

    def test_address_spans_and_write_collisions(self):
        for p, (grid, _, _, reads, writes, weights) in CASES.items():
            with self.subTest(pso=p):
                g = self.generator(p)
                msl = (self.folder / f"{p}.metal").read_text()
                loads = {"scratch": [], "initializer": []}
                stores = []
                for item in g.sequences.values():
                    if item["operation"] not in ("load", "store"):
                        continue
                    buf = g.resource(item["resource_handle"])
                    var = "v" + item["offset"][1:]
                    step, code = int(item["stride"]), item["type_code"]
                    if item["operation"] == "store":
                        self.assertEqual((buf, code), ("scratch", 0x94))
                        stores.append((var, step))
                    else:
                        self.assertIn(code, (4, 0x94, 0xa6))
                        loads[buf].append((var, step * 15 + (64 if code == 0xa6 else 32)))
                counters = {115: ("v3395", "v3400"), 117: ("v7316", "v7321"),
                            119: ("v5063", "v5068")}.get(p, ())
                # A normal store touches 16 spans of 32 bytes. The two LDS
                # passes instead use explicit uint4 writes by the lower lanes.
                inner = list(itertools.product(range(3 if p == 119 else 2), range(2))) if counters else [(0, 0)]
                lanes, width = 16, 32
                if p in (110, 147):
                    self.assertFalse(stores)
                    raw = re.findall(r"scratch\[\(\((v\d+)\) >> 2\) \+ 0u\] =", msl)
                    self.assertEqual(len(raw), 8)
                    stores = [(v, 0) for v in raw]
                    counters = ("v9", "unused")
                    inner = [(lane, 0) for lane in range(16)]
                    lanes, width = 1, 16
                targets = {v for part in (*loads.values(), stores) for v, _ in part}
                evaluate = address_program(msl, targets, counters)
                spans = {key: [2**32, 0] for key in loads}
                written = []
                for x, y, z in itertools.product(*map(range, grid)):
                    for t, k in inner:
                        values = evaluate(x, y, z, t, k)
                        written.extend(values[v] + lane * step for v, step in stores for lane in range(lanes))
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

    def test_reject_bad_inputs_and_edges(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-108.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "108 DXIL"):
                join.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("bad IR")
            with self.assertRaisesRegex(ValueError, "108 IR"):
                join.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())
        for index, targets in ((108, "2005u : 1997u"), (110, "1425u : 1291u"),
                               (115, "3663u : 3762u"), (145, "1810u : 1812u")):
            base = self.generator(index).generate()
            self.assertIn(targets, base)
            with self.assertRaisesRegex(ValueError, "unexpected edge"):
                join.convert(index, base.replace(targets, " : ".join(reversed(targets.split(" : ")))))


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
