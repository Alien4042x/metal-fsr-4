"""Check the direct FP16 outputs against the saved matrix programs."""
import itertools
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stem import output
from front.test_join import address_program


ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/matrix"
PASSES = (2, 4, 6, 10, 12, 14, 57, 59, 86, 88, 119)


class OutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p: (ROOT / f"{p}.metal").read_text() for p in PASSES}
        cls.variants = {p: output.convert(p, src) for p, src in cls.sources.items()}

    def test_prefix_and_arithmetic(self):
        for p, src in self.sources.items():
            with self.subTest(p=p):
                head, old = src.split("    do {\n", 1)
                self.assertTrue(self.variants[p].startswith(head))
                new = self.variants[p][len(head):]
                self.assertNotIn("while (", new)
                self.assertNotIn("predecessor", new)
                count = int(re.search(r"uint local_10\[(\d+)\]", head)[1])
                slot, = set(re.findall(r"constants\[(\d+)u\]", old))
                self.assertIn(f"const uint2 extent = constants[{slot}u].xy;", new)
                self.assertIn("const uint x = gid.x * 32u + (waveLane & 15u);", new)
                for tile in range(2):
                    self.assertIn(f"valid{tile} = x + {tile * 16}u < extent.x && gid.y < extent.y;", new)
                self.assertIn(" > 0.0f;", old)
                slope, = re.findall(r" \* as_type<float>\((0x[0-9a-f]+u)\);", old)
                self.assertIn(f"const float slope = as_type<float>({slope});", new)
                self.assertEqual(old.count("as_type<uint>(float(half(as_type<float>("), 8)
                self.assertEqual(new.count("dst["), count)
                self.assertIn("device half *dst = reinterpret_cast<device half*>(scratch);", new)
                for i in range(count):
                    self.assertIn(f"const float out{i} = as_type<float>(local_10[{i}u]);", new)
                    self.assertIn(f"half(float(half(out{i} > 0.0f ? out{i} : out{i} * slope))) : half(0.0f);", new)

    def test_addresses(self):
        # Trace the original scalar SSA expressions back to gid and the two
        # PHIs. Recover the new strides from emitted code, independently of LAYOUT.
        for p, src in self.sources.items():
            with self.subTest(p=p):
                old = src.split("    do {\n", 1)[1]
                store = old.split("    { // block ")[-3]
                counters = tuple(re.findall(r"(v\d+) = \(predecessor", old)[:2])
                inner, outer = map(int, re.findall(r"v\d+ = v\d+ == (\d+)u;", old))
                indices = re.findall(r"= local_10\[(v\d+)\];", store)
                self.assertEqual(len(indices), 8)
                address, = set(re.findall(r"scratch\)\[\(\((v\d+) \+", store))
                trace = address_program(src, set(indices) | {address}, counters)
                new = self.variants[p]
                start, zstep, ystep = map(int, re.search(
                    r"const uint base = (\d+)u \+ gid.z \* (\d+)u \+ \(gid.y \+ 1u\) \* (\d+)u "
                    r"\+ \(x \+ 1u\) \* 16u \+ \(waveLane >> 4\);", new).groups())
                stores = {int(i): (int(delta), int(tile)) for delta, tile, i in re.findall(
                    r"dst\[base \+ (\d+)u\] = valid(\d) \? half\(float\(half\(out(\d+) >", new)}
                self.assertEqual(len(stores), 8 * outer * inner)
                # Compare the per-slot mapping and byte offset for every lane.
                for plane, tile in itertools.product(range(outer), range(inner)):
                    values = trace(0, 0, 0, plane, tile)
                    for slot, reg in enumerate(indices):
                        delta, mask = stores[values[reg]]
                        self.assertEqual(mask, tile)
                        self.assertIn(f"(({address} + ((waveLane + {slot*32}u) & 15u) * 32 "
                                      f"+ ((waveLane + {slot*32}u) >> 4) * 2u)) / 2u]", store)
                        for lane in range(32):
                            packed = lane + slot * 32
                            original = values[address] + (packed & 15) * 32 + (packed >> 4) * 2
                            direct = start + ystep + ((lane & 15) + 1) * 16 + (lane >> 4) + delta
                            self.assertEqual(original, direct * 2)
                # The lane displacement is group-independent. Check all groups
                # in the recorded grid, plus z=1 to cover the plane stride.
                grid = (4, 48) if p in (57, 59, 119) else (7, 96)
                for x, y, z in [*itertools.product(*map(range, grid), (0,)), (0, 0, 1)]:
                    base = start + z * zstep + (y + 1) * ystep + (x * 32 + 1) * 16
                    for plane, tile in itertools.product(range(outer), range(inner)):
                        values = trace(x, y, z, plane, tile)
                        delta, _ = stores[values[indices[0]]]
                        self.assertEqual(values[address], 2 * (base + delta))

    def test_reject_other_sources(self):
        self.assertEqual(output.PASSES, PASSES)
        for p, src in self.sources.items():
            with self.subTest(p=p):
                for bad in ("", src + " ", src.replace("0x3e4ccccdu", "0x3e4cccccu"), self.variants[p]):
                    with self.assertRaises(ValueError):
                        output.convert(p, bad)
        for p in (4, 8):
            with self.assertRaises(ValueError):
                output.convert(p, self.sources[2])


if __name__ == "__main__":
    unittest.main()
