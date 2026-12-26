"""Compare FG 4.0.1 PSOs 3..56 with original non-matrix DXIL on CPU."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from early.test_odd import disassemble
from front.test_padding import PREAMBLE, host_ir
from stem import padding


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = padding.raw_shaders()

    def test_padding(self):
        matrix = {*range(4, 17, 2), 20, 22, 24, 26, *range(29, 51, 3), 52}
        self.assertEqual(set(self.raw), set(range(3, 57)) - matrix)
        sources, _ = padding.programs()
        limit = 0
        for i, blob in self.raw.items():
            with self.subTest(index=i):
                ir = disassemble(blob)
                msl = sources[i].decode()
                self.assertIn(f'define void @mlfi_4k_pass{i}()', ir)
                self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                self.assertNotIn('@', msl)
                self.assertEqual(padding.threads(i), (8, 8, 1) if i == 18 else (32, 1, 1))
                x, y, z = padding.threads(i)
                node = 9 if i in padding.PREFETCH else 11
                self.assertIn(f'i32 4, !{node}}}\n!{node} = !{{i32 {x}, i32 {y}, i32 {z}}}', ir)
                if i in padding.PREFETCH:
                    self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['1'])
                    continue
                self.assertEqual(re.findall(r'%dx.types.ResBind \{ (.*?) \}', ir),
                                 ['i32 0, i32 0, i32 0, i8 1', 'i32 1, i32 1, i32 0, i8 2'])
                self.assertIn('i32 13, i32 1472', ir)
                self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['0', '2'])
                if i in (18, 54):
                    slots = ['1', '10'] if i == 18 else ['1', '23', '24']
                    self.assertEqual(re.findall(r'cbufferLoadLegacy.i32\(.*?i32 (\d+)\)', ir), slots)
                    self.assertEqual(set(re.findall(r'constants\[(\d+)\]', msl)), set(slots))
                    continue
                slot, w, h, size, offsets = padding.layout(i)
                self.assertIn(f'constants[{slot}].xy', msl)
                self.assertIn(f'%3, i32 {slot})', ir)
                self.assertIn(f'%8 = sub i32 {w - 1}, %6', ir)
                self.assertIn(f'%9 = sub i32 {h - 1}, %7', ir)
                if size == 36:
                    self.assertIn('%44 = mul i32 %42, 36', ir)
                else:
                    self.assertIn(f'%44 = shl i32 %42, {size.bit_length()-1}', ir)
                self.assertIn(f'tertiary.i32(i32 49, i32 {w*size}, i32 %43, i32 %44)', ir)
                self.assertIn(f'xy.y * {w*size}u + xy.x * {size}u', msl)
                adds = dict(re.findall(r'%(\d+) = add i32 %45, (\d+)', ir))
                adds['45'] = '0'
                writes = re.findall(r'call void @dx.op.rawBufferStore.i32\(.*?, i32 %(\d+), '
                                    r'i32 undef, (.*?), i8 (\d+), i32 4\)', ir)
                self.assertEqual(len(writes), ir.count('call void @dx.op.rawBufferStore'))
                self.assertEqual([int(adds[v]) for v, _, _ in writes], offsets)
                unit = 12 if size == 36 else min(size, 16)
                for _, vals, mask in writes:
                    self.assertEqual(int(mask), (1 << (unit // 4)) - 1)
                    self.assertEqual(vals.split(', '), ['i32 0'] * (unit//4) + ['i32 undef'] * (4-unit//4))
                limit = max(limit, offsets[-1] + (w*h-1) * size + unit)
        self.assertEqual(limit, 9853584)

    def test_prefetch(self):
        self.assertEqual(tuple(padding.PREFETCH), tuple(range(28, 50, 3)))
        original = disassemble(self.raw[28])
        self.assertIn('!4 = !{!5, null, null, null}', original)
        self.assertIn('%struct.ByteAddressBuffer* undef, !"", i32 0, i32 0, i32 1, i32 11', original)
        self.assertIn('%dx.types.ResBind zeroinitializer, i32 0, i1 false', original)
        self.assertIn('icmp ugt i32 %2, 166079', original)
        self.assertIn('shl i32 %2, 2', original)
        self.assertIn('add i32 %6, 430592', original)
        self.assertIn('threadIdInGroup.i32(i32 95, i32 0)', original)
        self.assertIn('addrspace(3) global [32 x i32]', original)
        self.assertIn('i32 %7, i32 undef, i8 1, i32 4)', original)
        self.assertIn('store i32 %10, i32 addrspace(3)* %11', original)
        self.assertNotIn('rawBufferStore', original)
        for i, base in padding.PREFETCH.items():
            with self.subTest(index=i):
                expected = original.replace('pass28', f'pass{i}').replace('430592', str(base))
                self.assertEqual(disassemble(self.raw[i]), expected)
                self.assertIn(f'weights[{base}u / 4u + i]', padding.prefetch(i))
        self.assertEqual(max(padding.PREFETCH.values()) + 166080 * 4, 5745152)

    def test_cpu(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            sources, _ = padding.programs()
            functions, calls = [], []
            for i, blob in self.raw.items():
                source = sources[i].decode().split('using namespace metal;')[1]
                source = re.sub(r'\[\[.*?\]\]', '', source).replace('device ', '').replace('kernel ', '')
                if i in padding.PREFETCH:
                    sources[i] = source.replace('volatile threadgroup uint keepAlive[32];', '')
                    calls.append(f'prefetch(fg401_pass{i}_native, {padding.PREFETCH[i]//4});')
                    continue
                ir = host_ir(disassemble(blob), i)
                if i == 54:  # Includes all types used by the other passes.
                    declarations = ir[:ir.index('define void')]
                functions.append(ir[ir.index('define void'):])
                functions_cpp = f'extern "C" void reference{i}(void*, uint4*, uint, uint, uint);\n'
                sources[i] = functions_cpp + source.replace('.xy;', '.xy();')
                if i in padding.BASES:
                    slot, w, h, _, _ = padding.layout(i)
                    calls.append(f'check(reference{i}, fg401_pass{i}_native, {slot}, {w}, {h});')
            (folder/'ref.ll').write_text(declarations + '\n'.join(functions))
            code = PREAMBLE + 'volatile uint keepAlive[32];\n' + '\n'.join(sources.values())
            code += DRIVER.replace('@CLEARS@', '\n'.join(calls))
            (folder/'main.cpp').write_text(code)
            subprocess.run(['clang++', '-std=c++17', '-O2', '-ffp-contract=off', '-Wno-override-module',
                            'ref.ll', 'main.cpp', '-o', 'check'], cwd=folder, check=True)
            subprocess.run([folder/'check'], check=True)

    def test_files(self):
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)
            (dest / 'loops').mkdir()
            matrix = dest / 'loops/52.metal'
            matrix.write_text('other generator')
            self.assertEqual(set(padding.generate(dest)), set(self.raw))
            self.assertEqual(matrix.read_text(), 'other generator')
            path = dest / 'loops/54.metal'
            path.write_text(path.read_text().replace('features[c]', 'features[c+1]'))
            with self.assertRaises(ValueError):
                padding.verify(dest)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                padding.verify(dest)


DRIVER = """
template<class T>
void check(void (*ref)(void*, uint4*, uint, uint, uint), void (*msl)(T*, const uint4*, uint),
           uint slot, uint w, uint h) {
    uint4 constants[92]{};
    std::vector<T> a(9853584 / sizeof(T));
    for (auto shape : {uint4(0,0), uint4(w-34,h-3), uint4(w-2,h-2), uint4(w-1,h-1)}) {
        constants[slot] = shape;
        std::memset(a.data(), 0xa5, a.size()*sizeof(T));
        auto b = a;
        for (uint t=0; t<2*w+34*h+32; ++t) {
            ref(a.data(), constants, t,0,0);
            msl(b.data(), constants, t);
        }
        assert(!memcmp(a.data(), b.data(), a.size()*sizeof(T)));
    }
}
void prefetch(void (*msl)(const uint*, uint, uint), uint base) {
    std::vector<uint> weights(10657152 / 4);
    for (uint i=0; i<166080; ++i) weights[base+i] = i+1;
    for (uint i=0; i<5191*32; ++i) {
        keepAlive[i%32] = 0;
        msl(weights.data(), i, i%32);
        assert(keepAlive[i%32] == (i<166080 ? i+1 : 0));
    }
}
int main() {
    @CLEARS@
    std::vector<half> a(9853584 / 2);
    uint seed = 43;
    for (auto& h : a) {
        seed = 1664525u * seed + 1013904223u;
        h = half((int(seed >> 16) - 32768) / 8192.0f);
    }
    auto b = a;
    uint4 constants[92]{};
    for (auto shape : {uint4(480,288), uint4(448,192), uint4(430,180), uint4(9,7)}) {
        constants[1] = shape;
        constants[10] = constants[23] = {(shape.x+3)/4, (shape.y+3)/4};
        constants[24] = {(shape.x+1)/2, (shape.y+1)/2};
        // The 3440x1440 capture has b1[1] = (448,192). Use its actual grids
        // and overdispatch the synthetic sizes to exercise both early exits.
        bool captured = shape.x == 448;
        for (uint y=0; y<(captured ? 6*8 : 80); ++y)
        for (uint x=0; x<(captured ? 14*8 : 128); ++x) {
            reference18(a.data(), constants, x,y,0);
            fg401_pass18_native(b.data(), constants, {x,y,0});
        }
        assert(!memcmp(a.data(), b.data(), a.size()*2));
        for (uint y=0; y<(captured ? 96 : 145); ++y)
        for (uint x=0; x<(captured ? 7*32 : 256); ++x) {
            reference54(a.data(), constants, x,y,0);
            fg401_pass54_native(b.data(), constants, {x,y,0});
            if (x >= 240 || y >= 144) continue;
            uint base = 6082576u/2 + ((y+1)*258+x+1)*32;
            assert(!memcmp(a.data()+base, b.data()+base, 64));
        }
        assert(!memcmp(a.data(), b.data(), a.size()*2));
    }
}
"""

if __name__ == '__main__':
    unittest.main()
