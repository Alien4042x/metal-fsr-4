"""Offline checks for the pinned E4M3 activation and accumulator rewrite."""
import ast
from pathlib import Path
import re
import struct
import unittest

if __package__:
    from . import activation
else:
    import activation


ROOT = Path(__file__).resolve().parents[3] / ".local/fg401/tail/matrix"


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources = {p: (ROOT / f"{p}.metal").read_text() for p in (166, 176, 186)}
        cls.outputs = {p: activation.convert(p, src) for p, src in cls.sources.items()}

    def test_decode(self):
        for byte in range(256):
            mag = byte & 127
            sign = (byte & 128) << 8
            exp, mantissa = divmod(mag, 8)
            reference = (1 + mantissa / 8) * 2**(exp-7) if exp else mantissa / 512
            reference = -reference if sign else reference
            bits = (mag << 7) + 0x2000 if mag >= 8 else struct.unpack("<H", struct.pack("<e", mag / 512))[0]
            actual = struct.pack("<H", bits | sign)
            if mag == 127:
                reference = float("nan")
                actual = struct.pack("<H", 0x7e00)
            self.assertEqual(struct.pack("<e", reference), actual, byte)

    def test_alignment(self):
        # A lower bound on trailing zeros in the uint address expressions.
        # Treat every grid coordinate as arbitrary, even outside the dispatch.
        def zeros(node):
            if isinstance(node, ast.Constant):
                n = node.value
                return (n & -n).bit_length() - 1 if n else 32
            if isinstance(node, ast.Attribute):
                self.assertEqual(node.value.id, "gid")
                return 0
            if isinstance(node, ast.Name):
                return zeros(ast.parse(defs[node.id], mode="eval").body)
            self.assertIsInstance(node, ast.BinOp)
            if isinstance(node.op, ast.LShift):
                return zeros(node.left) + node.right.value
            if isinstance(node.op, ast.Mult):
                return zeros(node.left) + zeros(node.right)
            self.assertIsInstance(node.op, (ast.Add, ast.BitOr))
            return min(zeros(node.left), zeros(node.right))

        for p, src in self.sources.items():
            defs = dict(re.findall(r"^        (v\d+) = (.*);$", re.sub(r"(\d)u\b", r"\1", src), re.M))
            bases = set(re.findall(r"uint off = (v\d+) \+", self.outputs[p]))
            self.assertEqual(len(bases), {166: 24, 176: 18, 186: 3}[p])
            for base in bases:
                self.assertGreaterEqual(zeros(ast.parse(defs[base], mode="eval").body), 4, base)

    def test_packed_transpose(self):
        for stride in (16, 32):
            rows = {}
            for lane in range(32):
                for word in range(2):
                    for byte in range(4):
                        packed = (lane >> 1)*stride + (lane & 1)*8 + 4*word + byte
                        rows[(2*lane + word)*4 + byte] = packed
            self.assertEqual(len(rows), 256)
            for lane in range(32):
                for slot in range(8):
                    r, c = divmod(lane + 32*slot, 16)
                    tile = (c//8)*128 + (r//8)*8
                    self.assertEqual(rows[tile + (c%8)*16 + r%8], c*stride + r)

    def test_schedule(self):
        for p, (sites, banks, b_tiles, packed) in {
            166: (96, 8, 24, 24), 176: (148, 26, 52, 36), 186: (12, 4, 3, 3)
        }.items():
            src, dst = self.sources[p], self.outputs[p]
            self.assertEqual(dst.count("simdgroup_load(acc"), banks * 4)
            self.assertEqual(dst.count("simdgroup_store(acc"), banks * 4)
            self.assertEqual(dst.count("simdgroup_load(act"), b_tiles * 4)
            self.assertEqual(dst.count("16, ulong2(0), true);"), packed * 4)
            self.assertEqual(dst.count("as_type<uchar4>(scratch["), packed * 2)
            self.assertEqual(dst.count("fg401_decode_fp8((scratch["), 48 if p == 176 else 0)
            for marker in ("reinterpret_cast<device ", "predecessor =", "// block "):
                self.assertEqual([x for x in src.splitlines() if marker in x],
                                 [x for x in dst.splitlines() if marker in x])
            # Reconstruct the C chains from local slots or previous result
            # registers and associate each B with its original input expression.
            defs = dict(re.findall(r"^        (v\d+) = (.*);$", src, re.M))
            old = src.splitlines()
            calls = re.findall(r"simdgroup_multiply_accumulate\((.*)\);", dst)
            expected, a_loads, previous, seen = [], [], {}, {}
            markers = [i for i, line in enumerate(old) if "simdgroup_load(a0," in line]
            self.assertEqual(len(markers), sites)
            for j, i in enumerate(markers):
                b = defs[re.search(r"float>\((v\d+)\)", old[i-28])[1]]
                c = re.search(r"float>\((v\d+)\)", old[i-27])[1]
                if defs[c].startswith("local_10["):
                    chain = int(re.search(r"\[(\d+)u", defs[c])[1])//8 + (14 if p == 176 else 0)
                else:
                    chain = previous.get(c, len(set(previous.values())))
                previous[old[i+15].split()[0]] = chain
                key = (b, chain if p == 176 and j < 36 else None)
                act = seen.setdefault(key, j)
                for k in (0, 8):
                    for row in (0, 8):
                        arg = old[i+row//4].strip()
                        a_loads.append(re.sub(r"(\d+)u \+ k", lambda m: f"{int(m[1])+k}u", arg))
                        for col in (0, 8):
                            name = f"acc{chain}_{row}{col}"
                            expected.append(f"{name}, a{row}, act{act}_{k}{col}, {name}")
            self.assertEqual(re.findall(r"simdgroup_load\(a[08], .*?\);", dst), a_loads)
            self.assertEqual(len(calls), sites*8)
            self.assertEqual(calls, expected)

    def test_reject(self):
        self.assertEqual(set(activation.PASSES), set(self.sources))
        for p, src in self.sources.items():
            for variant in (src + " ", self.outputs[p], src.replace("k+=8", "k+=4", 1)):
                with self.assertRaises(ValueError):
                    activation.convert(p, variant)
            with self.assertRaises(ValueError):
                activation.convert(154, src)


if __name__ == "__main__":
    unittest.main()
