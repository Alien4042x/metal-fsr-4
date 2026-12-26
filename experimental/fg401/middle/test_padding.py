"""Compare FG 4.0.1 PSOs 107..148 with original non-matrix DXIL on CPU."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from early.test_odd import disassemble
from front.test_padding import PREAMBLE, host_ir
from middle import padding


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = padding.raw_shaders()

    def test_padding(self):
        matrix = {108, 110, 115, 117, 119, 121, 124, 127, 130, 133, 136, 139, 142, 145, 147}
        self.assertEqual(set(self.raw), set(range(107, 149)) - matrix)
        sources, _ = padding.programs()
        self.assertEqual(padding.THREADS, (32, 1, 1))
        limit = 0
        for i, blob in self.raw.items():
            with self.subTest(index=i):
                ir = disassemble(blob)
                msl = sources[i].decode()
                self.assertIn(f'define void @mlfi_4k_pass{i}()', ir)
                if i in padding.PREFETCH:
                    self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                    self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['1'])
                    self.assertIn('i32 4, !9}\n!9 = !{i32 32, i32 1, i32 1}', ir)
                    continue
                self.assertIn('i32 4, !11}\n!11 = !{i32 32, i32 1, i32 1}', ir)
                self.assertEqual(re.findall(r'%dx.types.ResBind \{ (.*?) \}', ir),
                                 ['i32 0, i32 0, i32 0, i8 1', 'i32 1, i32 1, i32 0, i8 2'])
                self.assertIn('i32 13, i32 1472', ir)
                self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['0', '2'])
                self.assertNotIn('@', msl)
                if i == 112:
                    self.assertEqual(re.findall(r'cbufferLoadLegacy.i32\(.*?i32 (\d+)\)', ir),
                                     ['53', '54'])
                    self.assertIn('constants[53].x', msl)
                    self.assertIn('constants[54].x', msl)
                    continue
                slot, w, h, size, offsets = padding.layout(i)
                self.assertIn(f'constants[{slot}].xy', msl)
                self.assertIn(f'%3, i32 {slot})', ir)
                self.assertIn(f'%8 = sub i32 {w - 1}, %6', ir)
                self.assertIn(f'%9 = sub i32 {h - 1}, %7', ir)
                self.assertIn(f'%44 = shl i32 %42, {size.bit_length()-1}', ir)
                self.assertIn(f'tertiary.i32(i32 49, i32 {w*size}, i32 %43, i32 %44)', ir)
                self.assertIn(f'xy.y * {w*size}u + xy.x * {size}u', msl)
                adds = dict(re.findall(r'%(\d+) = add i32 %45, (\d+)', ir))
                writes = re.findall(r'call void @dx.op.rawBufferStore.i32\(.*?, i32 %(\d+), '
                                    r'i32 undef, (.*?), i8 (\d+), i32 4\)', ir)
                self.assertEqual(len(writes), ir.count('call void @dx.op.rawBufferStore'))
                self.assertEqual([int(adds[v]) for v, _, _ in writes], offsets)
                unit = 8 if i == 114 else 16
                for _, vals, mask in writes:
                    self.assertEqual(mask, '3' if i == 114 else '15')
                    self.assertEqual(vals.split(', '), ['i32 0'] * (unit//4) + ['i32 undef'] * (4-unit//4))
                self.assertEqual([int(x) for x in re.findall(
                    rf'scratch\[\(offset \+ (\d+)u\) / {unit}u\] = uint{unit//4}\(0\);', msl)], offsets)
                limit = max(limit, offsets[-1] + (w*h-1) * size + unit)
        self.assertEqual(limit, 28084784)

    def test_prefetch(self):
        self.assertEqual(tuple(padding.PREFETCH), tuple(range(123, 145, 3)))
        original = disassemble(self.raw[123])
        self.assertIn('!4 = !{!5, null, null, null}', original)
        self.assertIn('%struct.ByteAddressBuffer* undef, !"", i32 0, i32 0, i32 1, i32 11', original)
        self.assertIn('%dx.types.ResBind zeroinitializer, i32 0, i1 false', original)
        self.assertIn('icmp ugt i32 %2, 10415', original)
        self.assertIn('shl i32 %2, 2', original)
        self.assertIn('add i32 %6, 10004096', original)
        self.assertIn('threadIdInGroup.i32(i32 95, i32 0)', original)
        self.assertIn('addrspace(3) global [32 x i32]', original)
        self.assertIn('i32 %7, i32 undef, i8 1, i32 4)', original)
        self.assertIn('store i32 %10, i32 addrspace(3)* %11', original)
        self.assertNotIn('rawBufferStore', original)
        for i, base in padding.PREFETCH.items():
            with self.subTest(index=i):
                expected = original.replace('pass123', f'pass{i}').replace('10004096', str(base))
                self.assertEqual(disassemble(self.raw[i]), expected)
                self.assertIn(f'weights[{base}u / 4u + i]', padding.prefetch(i))
        self.assertEqual(max(padding.PREFETCH.values()) + 10416 * 4, 10337856)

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
                if i == 112:  # Only this pass uses the raw-buffer load return type.
                    declarations = ir[:ir.index('define void')]
                functions.append(ir[ir.index('define void'):])
                functions_cpp = f'extern "C" void reference{i}(void*, uint4*, uint, uint, uint);\n'
                sources[i] = functions_cpp + source.replace('.xy;', '.xy();')
                if i != 112:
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
            self.assertEqual(set(padding.generate(dest)), set(self.raw))
            path = dest / 'loops/112.metal'
            path.write_text(path.read_text().replace('features[18]', 'features[17]'))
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
    std::vector<T> a(28084784 / sizeof(T));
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
    for (uint i=0; i<10416; ++i) weights[base+i] = i+1;
    for (uint i=0; i<326*32; ++i) {
        keepAlive[i%32] = 0;
        msl(weights.data(), i, i%32);
        assert(keepAlive[i%32] == (i<10416 ? i+1 : 0));
    }
}
int main() {
    @CLEARS@
    std::vector<half> a(28084784 / 2);
    uint seed = 43;
    for (auto& h : a) {
        seed = 1664525u * seed + 1013904223u;
        h = half((int(seed >> 16) - 32768) / 8192.0f);
    }
    auto b = a;
    uint4 constants[92]{};
    for (auto shape : {uint4{480,288,480,288}, uint4{430,180,430,180},
                       uint4{8,5,8,5}, uint4{320,144,430,180}}) {
        constants[53] = {shape.x,shape.y};
        constants[54] = {shape.z,shape.w};
        for (uint y=0; y<=288; ++y)
        for (uint x=0; x<=480; ++x) {
            reference112(a.data(), constants, x,y,0);
            fg401_pass112_native(b.data(), constants, {x,y,0});
            for (auto start : {5032080u, 19138864u}) {
                uint width = start == 5032080u ? 4u : 32u;
                uint base = start/2 + ((y+1)*482+x+1)*width;
                assert(!memcmp(a.data()+base, b.data()+base, width*2));
            }
        }
        assert(!memcmp(a.data(), b.data(), a.size()*2));
    }
}
"""

if __name__ == '__main__':
    unittest.main()
