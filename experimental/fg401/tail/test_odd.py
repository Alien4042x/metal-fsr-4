"""Offline cross-checks against the provider's original DXIL kernels."""
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import unittest

import odd


def disassemble(blob):
    if odd.dxbc_at(blob, 0) != blob:
        raise ValueError('bad DXBC')
    count, = struct.unpack_from('<I', blob, 28)
    pos, = [p for p in struct.unpack_from(f'<{count}I', blob, 32) if blob[p:p+4] == b'DXIL']
    length, = struct.unpack_from('<I', blob, pos + 4)
    chunk = blob[pos + 8:pos + 8 + length]
    offset, size = struct.unpack_from('<II', chunk, 16)
    code = chunk[8 + offset:8 + offset + size]
    if len(code) != size or not code.startswith(b'BC\xc0\xde'):
        raise ValueError('bad bitcode')
    return subprocess.check_output(['/opt/homebrew/opt/llvm@15/bin/llvm-dis', '-o', '-', '-'],
                                   input=code).decode()


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = odd.raw_shaders()

    def test_padding(self):
        self.assertEqual(set(self.raw), set(range(155, 188, 2)))
        self.assertEqual(odd.THREADS, (32, 1, 1))
        for i, blob in self.raw.items():
            with self.subTest(index=i):
                ir = disassemble(blob)
                msl = odd.padding(i)
                self.assertIn(f'define void @mlfi_4k_pass{i}()', ir)
                self.assertIn('i32 4, !11}\n!11 = !{i32 32, i32 1, i32 1}', ir)
                self.assertEqual(re.findall(r'%dx.types.ResBind \{ (.*?) \}', ir),
                                 ['i32 0, i32 0, i32 0, i8 1', 'i32 1, i32 1, i32 0, i8 2'])
                self.assertIn('i32 13, i32 1472', ir)
                self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['0', '2'])
                self.assertNotIn('@', msl)

                slot = re.search(r'cbufferLoadLegacy.i32\(.*?i32 (\d+)\)', ir)[1]
                width, height = re.findall(r'%[89] = sub i32 (\d+), %[67]', ir)
                self.assertIn(f'constants[{slot}].xy', msl)
                self.assertIn(f'min({width}u - shape.x, 33u)', msl)
                self.assertIn(f'min({height}u - shape.y, 1u)', msl)
                self.assertIn('binary.i32(i32 40, i32 %8, i32 33)', ir)
                self.assertIn('binary.i32(i32 40, i32 %9, i32 1)', ir)
                shift = int(re.search(r'%44 = shl i32 %42, (\d+)', ir)[1])
                row = re.search(r'tertiary.i32\(i32 49, i32 (\d+), i32 %43, i32 %44\)', ir)[1]
                self.assertIn(f'xy.y * {row}u + xy.x * {1 << shift}u', msl)

                # Resolve each actual rawBufferStore address, including direct writes at base 0.
                adds = dict(re.findall(r'%(\d+) = add (?:nsw )?i32 %45, (\d+)', ir))
                adds['45'] = '0'
                writes = re.findall(r'call void @dx.op.rawBufferStore.i32\(.*?, i32 %(\d+), '
                                    r'i32 undef, (?:i32 0, ){4}i8 15, i32 4\)', ir)
                self.assertEqual(len(writes), ir.count('call void @dx.op.rawBufferStore'))
                self.assertEqual([adds[v] for v in writes],
                                 re.findall(r'scratch\[\(offset \+ (\d+)u\) / 16u\] = uint4\(0\);', msl))

    def test_155_layout(self):
        self.assertEqual(odd.layout(155), (73, 962, 542, 32, [25027392, 25027408, 41712320, 41712336]))
        # Both endpoints use identical border math. Only the slot and store bases differ.
        original = disassemble(self.raw[187])
        expected = original.replace('pass187', 'pass155').replace('%3, i32 89)', '%3, i32 73)')
        for a, b in zip(odd.layout(187)[-1], odd.layout(155)[-1]):
            expected = expected.replace(f'add i32 %45, {a}', f'add i32 %45, {b}')
        self.assertEqual(disassemble(self.raw[155]), expected)

    def test_corruption(self):
        with self.assertRaisesRegex(ValueError, 'bad DXBC'):
            disassemble(self.raw[187][:-1])
        with self.assertRaises(ValueError):
            odd.padding(158)
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)
            self.assertEqual(odd.generate(dest).keys(), self.raw.keys())
            path = dest / 'loops/187.metal'
            path.write_text(path.read_text().replace('32u;', '16u;'))
            with self.assertRaisesRegex(ValueError, 'wrong input'):
                odd.verify(dest)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                odd.verify(dest)


if __name__ == '__main__':
    unittest.main()
