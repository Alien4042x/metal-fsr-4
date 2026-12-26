"""Offline checks for the three FG join passes. Supply the reference work directory."""
import itertools
import operator
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from front import join


# Grid, source stride, number of 16x16 multiplies, exclusive byte ranges in scratch
# and the initializer. The first and last byte of a span can enclose row gaps.
CASES = {
    86: ((7, 96, 1), 128, 48, (9642480, 15563120), (18565776, 21768016), (8499584, 8512064)),
    88: ((7, 96, 1), 32, 162, (18557488, 21776304), (7363984, 10566224), (8512128, 8553792)),
    90: ((7, 48, 6), 64, 12, (7363984, 10566224), (10976016, 12714320), (8553856, 8591104)),
}


def address_program(msl, targets, counters):
    """Trace only scalar offset calculations, stopping at gid and loop counters."""
    ops = {"+": operator.add, "*": operator.mul, "|": operator.or_, "&": operator.and_,
           ">>": operator.rshift, "<<": operator.lshift}
    needed = set(targets)
    program, constants = [], {None: 0}
    assignments = re.findall(r"^        (v\d+) = (.*);$", msl, re.M)
    for target, rhs in reversed(assignments):
        if target not in needed or target in counters:
            continue
        needed.remove(target)
        if rhs in ("gid.x", "gid.y", "gid.z"):
            program.append((target, operator.add, rhs, None, None))
            continue
        m = re.fullmatch(r"(v\d+|\d+u) (\+|\*|\||&|>>|<<) (v\d+|\d+u)(?: \+ (v\d+|\d+u))?", rhs)
        if not m:
            raise ValueError(f"unrecognized address computation {target} = {rhs}")
        a, op, b, c = m.groups()
        for value in (a, b, c):
            if value and value.startswith("v"):
                needed.add(value)
            elif value:
                constants[value] = int(value[:-1])
        program.append((target, ops[op], a, b, c))
    if needed.difference(counters):
        raise ValueError(f"missing address dependencies {needed}")
    program.reverse()

    def evaluate(x, y, z, plane, tile):
        values = {**constants, "gid.x": x, "gid.y": y, "gid.z": z}
        if counters:
            values[counters[0]], values[counters[1]] = plane, tile
        for target, op, a, b, c in program:
            values[target] = op(values[a], values[b]) + values[c]
        return values

    return evaluate


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dest = Path(tmp.name)
        cls.folder = cls.dest / "loops"
        cls.folder.mkdir()
        (cls.folder / "87.metal").write_text("padding")
        join.generate(work, cls.dest)

    def generator(self, index):
        ir = (work / f"fg-shader-{index:03d}.bin.ll").read_text().rstrip("\0")
        return join.ResidualGenerator(ir, index)

    def test_loops(self):
        self.assertEqual(set(join.PINS), set(CASES))
        self.assertEqual((self.folder / "87.metal").read_text(), "padding")
        for index, (_, _, count, *_) in CASES.items():
            with self.subTest(index=index):
                g = self.generator(index)
                prefix, blocks = join.structured.split_blocks(g.generate())
                loops = (self.folder / f"{index}.metal").read_text()
                self.assertTrue(loops.startswith(prefix))
                self.assertIn(f"kernel void fg401_pass{index}_native(", prefix)
                self.assertIn("NumThreads=(32,1,1)", "\n".join(g.lines))
                self.assertIn("i32 0, i32 0, i32 0, i8 1", g.definitions["%2"])
                self.assertIn("%dx.types.ResBind zeroinitializer", g.definitions["%3"])
                self.assertIn("i32 1, i32 1, i32 0, i8 2", g.definitions["%4"])
                self.assertIn("i32 13, i32 1472", "\n".join(g.lines))
                self.assertEqual(re.findall(r"\*(\w+) \[\[buffer\((\d+)\)\]\]", prefix),
                                 [("scratch", "0"), ("initializer", "1"), ("constants", "2")])
                self.assertNotIn("switch (pc)", loops)
                self.assertEqual(len(blocks), 12 if index == 90 else 16)
                self.assertCountEqual(map(int, re.findall(r"// block (\d+)", loops)), blocks)
                for key, (body, _, targets) in blocks.items():
                    end = f"predecessor = {key}u;" if targets else "return;"
                    block = f"    {{ // block {key}\n"
                    if body:
                        block += body + "\n"
                    self.assertIn(block + f"        {end}\n    }}", loops)
                self.assertEqual(blocks[0][0].count("simdgroup_multiply_accumulate("), count)
                self.assertEqual(loops.count("simdgroup_barrier("), count * 3)
                self.assertEqual(loops.count("while (true) {"), 2)
                self.assertEqual(loops.count("} while (!v"), 0 if index == 90 else 2)
                self.assertEqual(re.findall(r"constants\[(\d+)u\]", loops), [str(index // 2 - 2)] * 2)
                self.assertIn(" > 0.0f;", loops)
                self.assertIn(" * as_type<float>(0x3e4ccccdu);", loops)
                self.assertEqual(loops.count("atomic_compare_exchange_weak_explicit("), 8)
                for label, (body, predicate, targets) in blocks.items():
                    if len(targets) != 2:
                        continue
                    yes, no = targets
                    if " > 0.0f;" in body or " || " in body:
                        self.assertIn(f"if ({predicate}) {{\n    {{ // block {yes}", loops)
                        if " > 0.0f;" in body:
                            self.assertIn(f"}} else {{\n    {{ // block {no}", loops)
                    elif " == 2u;" in body or " == 3u;" in body:
                        self.assertIn(f"}} while (!{predicate});", loops)
                    else:
                        self.assertIn(f"if (!{predicate}) break;\n    {{ // block {yes}", loops)

    def test_scratch_ranges(self):
        # All cooperative loads execute before divergence. A 16x16 FP16 tile
        # touches 16 spans of 32 bytes, with a larger stride on downsampling.
        for index, (grid, stride, count, reads, writes, weights) in CASES.items():
            with self.subTest(index=index):
                msl = (self.folder / f"{index}.metal").read_text()
                g = self.generator(index)
                loads = {"scratch": [], "initializer": []}
                stores = []
                for item in g.sequences.values():
                    if item["operation"] not in ("load", "store"):
                        continue
                    buf = g.resource(item["resource_handle"])
                    var = "v" + item["offset"][1:]
                    code, step = item["type_code"], int(item["stride"])
                    if item["operation"] == "store":
                        self.assertEqual((buf, code, step), ("scratch", 0x94, 32))
                        stores.append(var)
                    else:
                        if buf == "scratch":
                            self.assertEqual((code, step), (0x94, stride))
                        else:
                            self.assertIn((code, step), ((0x04, 32), (0xa6, 0)))
                        loads[buf].append((var, step * 15 + (64 if code == 0xa6 else 32)))
                self.assertEqual(len(loads["scratch"]), count)
                self.assertEqual(len(loads["initializer"]), count + (1 if index == 90 else 6))
                store, = stores
                counters = {86: ("v5063", "v5068"), 88: ("v16180", "v16185"), 90: ()}[index]
                targets = {v for group in loads.values() for v, _ in group} | {store}
                evaluate = address_program(msl, targets, counters)
                spans = {key: [2**32, 0] for key in loads}
                tiles = set()
                for x, y, z in itertools.product(*map(range, grid)):
                    for plane, tile in (itertools.product(range(3), range(2)) if counters else [(0, 0)]):
                        values = evaluate(x, y, z, plane, tile)
                        tiles.add(values[store])
                        if plane or tile:
                            continue
                        for key, group in loads.items():
                            low, high = spans[key]
                            spans[key] = [min(low, min(values[v] for v, _ in group)),
                                          max(high, max(values[v] + width for v, width in group))]
                self.assertEqual(tuple(spans["scratch"]), reads)
                self.assertEqual(tuple(spans["initializer"]), weights)
                self.assertEqual((min(tiles), max(tiles) + 512), writes)
                self.assertEqual(len(tiles), 2016 if index == 90 else 4032)
                self.assertTrue(all(b - a >= 512 for a, b in itertools.pairwise(sorted(tiles))))
                self.assertTrue(writes[1] <= reads[0] or reads[1] <= writes[0])

    def test_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            path = folder / "fg-shader-086.bin"
            data = (work / path.name).read_bytes()
            path.write_bytes(bytes([data[0] ^ 1]) + data[1:])
            with self.assertRaisesRegex(ValueError, "86 DXIL"):
                join.generate(folder, folder / "out")
            path.write_bytes(data)
            path.with_suffix(".bin.ll").write_text("bad IR")
            with self.assertRaisesRegex(ValueError, "86 IR"):
                join.generate(folder, folder / "out")
            self.assertFalse((folder / "out").exists())
        for index, targets in ((86, "5064u : 5067u"), (88, "16276u : 16284u"), (90, "1250u : 1293u")):
            base = self.generator(index).generate()
            self.assertIn(targets, base)
            with self.assertRaisesRegex(ValueError, "unexpected edge"):
                join.convert(index, base.replace(targets, " : ".join(reversed(targets.split(" : ")))))
        with self.assertRaisesRegex(ValueError, "missing address"):
            address_program("", {"v8"}, ())
        with self.assertRaisesRegex(ValueError, "unrecognized address"):
            address_program("        v8 = unknown;", {"v8"}, ())


if __name__ == "__main__":
    work = Path(sys.argv.pop(1))
    unittest.main()
