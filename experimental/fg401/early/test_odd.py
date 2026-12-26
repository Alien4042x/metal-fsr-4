"""Offline checks for early padding, including the actual DXIL store addresses."""
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from early import odd
from tail import odd as tail


def disassemble(blob):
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
    def test_padding(self):
        raw = odd.raw_shaders()
        self.assertEqual(set(raw), set(range(91, 106, 2)))
        self.assertEqual(odd.THREADS, (32, 1, 1))
        # PSO 155 shares the border math and the 32-byte pixel size.
        reference = disassemble(tail.raw_shaders()[155])
        border = reference[reference.index('  %6 = extract'):reference.index('  %45 = call')]
        border = border.replace('961, %6', '129, %6').replace('541, %7', '73, %7')
        border = border.replace('label %56', 'label %72')
        for i, blob in raw.items():
            with self.subTest(index=i):
                ir = disassemble(blob)
                msl = odd.padding(i)
                self.assertIn(f'define void @mlfi_4k_pass{i}()', ir)
                self.assertIn('i32 4, !11}\n!11 = !{i32 32, i32 1, i32 1}', ir)
                self.assertEqual(re.findall(r'%dx.types.ResBind \{ (.*?) \}', ir),
                                 ['i32 0, i32 0, i32 0, i8 1', 'i32 1, i32 1, i32 0, i8 2'])
                self.assertIn('i32 13, i32 1472', ir)
                self.assertIn(border, ir)
                self.assertIn('tertiary.i32(i32 49, i32 4160, i32 %43, i32 %44)', ir)
                slot = re.search(r'cbufferLoadLegacy.i32\(.*?i32 (\d+)\)', ir)[1]
                self.assertIn(f'constants[{slot}].xy', msl)
                self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['0', '2'])
                self.assertIn('xy.y * 4160u + xy.x * 32u', msl)
                self.assertNotIn('@', msl)
                adds = dict(re.findall(r'%(\d+) = add i32 %45, (\d+)', ir))
                writes = re.findall(r'call void @dx.op.rawBufferStore.i32\(.*?, i32 %(\d+), '
                                    r'i32 undef, (?:i32 0, ){4}i8 15, i32 4\)', ir)
                self.assertEqual(len(writes), 12)
                self.assertEqual(len(writes), ir.count('call void @dx.op.rawBufferStore'))
                self.assertEqual([adds[v] for v in writes],
                                 re.findall(r'scratch\[\(offset \+ (\d+)u\) / 16u\] = uint4\(0\);', msl))

    def test_files(self):
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)
            folder = dest / 'loops'
            folder.mkdir()
            other = folder / '92.metal'
            other.write_text('leave even kernel alone')
            hashes = odd.generate(dest)
            self.assertEqual(set(hashes), set(range(91, 106, 2)))
            self.assertEqual(other.read_text(), 'leave even kernel alone')
            path = folder / '91.metal'
            path.write_text(path.read_text().replace('32u;', '16u;'))
            with self.assertRaisesRegex(ValueError, 'wrong input'):
                odd.verify(dest)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                odd.verify(dest)
        for i in (89, 92, 107, 155):
            with self.assertRaises(ValueError):
                odd.padding(i)


if __name__ == '__main__':
    unittest.main()
