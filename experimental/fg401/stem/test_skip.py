"""Offline checks against the saved direct-load FP16 matrix shaders."""
from pathlib import Path
import re
import struct
import unittest

if __package__:
    from . import skip
else:
    import skip


ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/matrix"
PASSES = (*range(92, 107, 2), *range(121, 143, 3))


class SkipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p: (ROOT / f"{p}.metal").read_text() for p in PASSES}
        cls.outputs = {p: skip.convert(p, src) for p, src in cls.sources.items()}

    def test_only_output_loops_change(self):
        self.assertEqual(skip.PASSES, PASSES)
        for p, src in self.sources.items():
            with self.subTest(p=p):
                head, body = src.split("    do {\n")
                self.assertTrue(self.outputs[p].startswith(head))
                tail = self.outputs[p][len(head):]
                self.assertEqual(tail.count("skipIn["), 16)
                self.assertEqual(tail.count("skipOut["), 16)
                self.assertNotRegex(tail, r"\b(for|while|do|predecessor)\b")
                self.assertIn(" = v10964 + v10953;" if p < 121 else " = v5618 + v5607;", body)
                self.assertIn(" * as_type<float>(0x3e4ccccdu);", body)
                self.assertEqual(body.count("float(half(as_type<float>"), 8)
                self.assertEqual(body.count("ushort(uint(as_type<ushort>(half("), 8)
                self.assertEqual(tail.count("("), tail.count(")"))
                self.assertTrue(tail.endswith(";\n}\n"))

    def test_bindings(self):
        for i, p in enumerate(PASSES):
            with self.subTest(p=p):
                a, b = (9202736, 7355696) if p < 121 else (6150320, 7073840)
                read, write = (b, a) if i % 2 else (a, b)
                if p == 92:
                    read = 10971824
                slot = i + (44 if p < 121 else 51)
                tail = self.outputs[p].split("    device half *skipData = ")[1]
                self.assertIn(f"skipExtent = constants[{slot}u].xy;", tail)
                self.assertIn(f"skipIn = skipData + {read // 2}u + skipBase;", tail)
                self.assertIn(f"skipOut = skipData + {write // 2}u + skipBase;", tail)
                self.assertIn("skipX = gid.x * 32u + (waveLane & 15u);", tail)
                self.assertIn("skipBase = (gid.z & 268435455u) * 153920u + (gid.y + 1u) * 2080u", tail)
                self.assertIn("+ (skipX + 1u) * 16u + (waveLane >> 4u);", tail)
                for tile in range(2):
                    self.assertIn(f"valid{tile} = skipX + {16*tile}u < skipExtent.x && gid.y < skipExtent.y;", tail)

    def test_byte_addresses(self):
        # Compare the original packed word/half selection with the generated
        # half index at both row and plane boundaries for each tensor layout.
        for p, last_plane in ((92, 5), (121, 2)):
            tail = self.outputs[p].split("    device half *skipData = ")[1]
            slots = re.findall(r"skipSum(\d+) = float\(skipIn\[(\d+)u\]\) \+ as_type<float>\(local_10\[(\d+)u\]\);", tail)
            stores = re.findall(r"skipOut\[(\d+)u\] = ", tail)
            self.assertEqual(len(slots), 16)
            self.assertEqual(stores, [off for _, off, _ in slots])
            for x in range(4):
                for y in (0, 47):
                    for z in (0, last_plane):
                        addresses = set()
                        for lane in range(32):
                            base = z * 153920 + (y + 1) * 2080 + (x * 32 + lane % 16 + 1) * 16 + lane // 16
                            for i, (result, off, local) in enumerate(slots):
                                tile, channel = divmod(i, 8)
                                self.assertEqual((int(result), int(local)), (i, i))
                                old = z * 307840 + (y + 1) * 4160 + (((x * 32 + tile * 16) << 5) | 32)
                                old += ((lane + channel * 32) & 15) * 32 + ((lane + channel * 32) >> 4) * 2
                                self.assertEqual((base + int(off)) * 2, old)
                                addresses.add(old)
                        self.assertEqual(len(addresses), 512)

    def test_activation_and_padding(self):
        for p, dst in self.outputs.items():
            with self.subTest(p=p):
                for i in range(16):
                    v = f"skipSum{i}"
                    tile, channel = divmod(i, 8)
                    offset = tile * 256 + channel * 2
                    self.assertIn(f"{v} = float(skipIn[{offset}u]) + as_type<float>(local_10[{i}u]);", dst)
                    self.assertIn(f"skipOut[{offset}u] = half(float(half(valid{tile} ? "
                                  f"({v} > 0.0f ? {v} : {v} * as_type<float>(0x3e4ccccdu)) : 0.0f)));", dst)
        # Exercise the exact FP32 constant and FP16 conversions on values
        # that distinguish a negative slope, signed zero, and masked zero.
        bits = re.search(r"skipSum0 \* as_type<float>\(0x([0-9a-f]+)u\)", self.outputs[92])[1]
        slope = struct.unpack(">f", bytes.fromhex(bits))[0]
        for value, valid, expected in ((-5.0, True, "bc00"), (1.0, True, "3c00"),
                                       (-0.0, True, "8000"), (-0.0, False, "0000"),
                                       (float("nan"), False, "0000")):
            active = value if value > 0 else value * slope
            f32 = struct.unpack(">f", struct.pack(">f", active if valid else 0.0))[0]
            rounded = struct.unpack(">e", struct.pack(">e", f32))[0]
            self.assertEqual(struct.pack(">e", rounded).hex(), expected)

    def test_reject_wrong_input(self):
        for p, src in self.sources.items():
            with self.subTest(p=p):
                for bad in (src + " ", src.replace("0x3e4ccccdu", "0x3e4cccccu"),
                            src.replace("307840u * v12", "307841u * v12"), self.outputs[p]):
                    with self.assertRaises(ValueError):
                        skip.convert(p, bad)
        for p in (94, 121, 154):
            with self.assertRaises(ValueError):
                skip.convert(p, self.sources[92])


if __name__ == "__main__":
    unittest.main()
