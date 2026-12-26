"""Cross-check the FG 4.0.1 front clears and resampler against original DXIL on CPU."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from early.test_odd import disassemble
from front import padding


def host_ir(text, index):
    """Keep the original SSA math and substitute CPU IR for the DirectX intrinsics."""
    types = text[text.index('%dx.types.Handle = type'):text.index('define void')]
    body = text.split(f'define void @mlfi_4k_pass{index}() {{\n')[1].split('\n}')[0]
    out = [types, 'declare float @llvm.floor.f32(float)']
    for op in ('smin.i32', 'smax.i32', 'umin.i32', 'maxnum.f32', 'minnum.f32'):
        typ = 'float' if op.endswith('f32') else 'i32'
        out.append(f'declare {typ} @llvm.{op}({typ}, {typ})')
    out.append(f'define void @reference{index}(i8* %u0, i8* %b1, i32 %x, i32 %y, i32 %z) {{')
    for no, line in enumerate(body.splitlines()):
        if '@dx.op.' not in line:
            out.append(line.replace(' fast ', ' '))
            continue
        op, args = re.search(r'@dx.op.(.*?)\((.*)\)', line).groups()
        var = line.strip().split()[0]
        tmp = f'%tmp{no}'
        arg = [s.split()[-1] for s in args.split(', ')]
        if op in ('createHandleFromBinding', 'annotateHandle'):
            code = 'freeze %dx.types.Handle zeroinitializer'
        elif op == 'threadId.i32':
            code = f'add i32 %{"xyz"[int(arg[1])]}, 0'
        elif op in ('cbufferLoadLegacy.i32', 'rawBufferLoad.i32'):
            typ, src, index = ('%dx.types.CBufRet.i32', '%b1', int(arg[2]) * 16) if op.startswith('cbuffer') else (
                '%dx.types.ResRet.i32', '%u0', arg[2])
            out += [f'{tmp} = getelementptr i8, i8* {src}, i32 {index}',
                    f'{tmp}p = bitcast i8* {tmp} to {typ}*']
            code = f'load {typ}, {typ}* {tmp}p, align 4'
        elif op == 'rawBufferStore.i32':
            out += [f'{tmp} = getelementptr i8, i8* %u0, i32 {arg[2]}',
                    f'{tmp}p = bitcast i8* {tmp} to i32*']
            for lane, value in enumerate(arg[4:8]):
                if int(arg[8]) & (1 << lane):
                    out += [f'{tmp}s{lane} = getelementptr i32, i32* {tmp}p, i32 {lane}',
                            f'store i32 {value}, i32* {tmp}s{lane}, align 4']
            continue
        elif op == 'tertiary.i32' and arg[0] == '49':
            out.append(f'{tmp} = mul i32 {arg[1]}, {arg[2]}')
            code = f'add i32 {tmp}, {arg[3]}'
        elif op in ('binary.i32', 'binary.f32'):
            func = {'35': 'maxnum.f32', '36': 'minnum.f32', '37': 'smax.i32',
                    '38': 'smin.i32', '40': 'umin.i32'}[arg[0]]
            typ = 'float' if op.endswith('f32') else 'i32'
            code = f'call {typ} @llvm.{func}({typ} {arg[1]}, {typ} {arg[2]})'
        elif op == 'unary.f32' and arg[0] == '27':
            code = f'call float @llvm.floor.f32(float {arg[1]})'
        elif op == 'legacyF16ToF32':
            out += [f'{tmp} = trunc i32 {arg[1]} to i16', f'{tmp}h = bitcast i16 {tmp} to half']
            code = f'fpext half {tmp}h to float'
        elif op == 'legacyF32ToF16':
            out += [f'{tmp} = fptrunc float {arg[1]} to half', f'{tmp}h = bitcast half {tmp} to i16']
            code = f'zext i16 {tmp}h to i32'
        else:
            raise ValueError(f'unsupported operation {line}')
        out.append(f'{var} = {code}')
    return '\n'.join(out + ['}', ''])


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = padding.raw_shaders()

    def test_padding(self):
        self.assertEqual(set(self.raw), {*range(58, 81, 2), 82, 83, 84, 85, 87, 89})
        sources, _ = padding.programs()
        self.assertEqual(padding.THREADS, (32, 1, 1))
        limit = 0
        for i, blob in self.raw.items():
            with self.subTest(index=i):
                ir = disassemble(blob)
                msl = sources[i].decode()
                self.assertIn(f'define void @mlfi_4k_pass{i}()', ir)
                self.assertIn('i32 4, !11}\n!11 = !{i32 32, i32 1, i32 1}', ir)
                self.assertEqual(re.findall(r'%dx.types.ResBind \{ (.*?) \}', ir),
                                 ['i32 0, i32 0, i32 0, i8 1', 'i32 1, i32 1, i32 0, i8 2'])
                self.assertIn('i32 13, i32 1472', ir)
                self.assertIn(f'kernel void fg401_pass{i}_native(', msl)
                self.assertEqual(re.findall(r'buffer\((\d+)\)', msl), ['0', '2'])
                self.assertNotIn('@', msl)
                if i == 83:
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
                unit = 8 if i == 85 else 16
                for _, vals, mask in writes:
                    self.assertEqual(mask, '3' if i == 85 else '15')
                    self.assertEqual(vals.split(', '), ['i32 0'] * (unit//4) + ['i32 undef'] * (4-unit//4))
                self.assertEqual([int(x) for x in re.findall(
                    rf'scratch\[\(offset \+ (\d+)u\) / {unit}u\] = uint{unit//4}\(0\);', msl)], offsets)
                limit = max(limit, offsets[-1] + (w*h-1) * size + unit)
        self.assertEqual(limit, 22173616)

    def test_cpu(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            sources, _ = padding.programs()
            functions, calls = [], []
            for i, blob in self.raw.items():
                ir = host_ir(disassemble(blob), i)
                if i == 83:  # Only this pass uses the raw-buffer load return type.
                    declarations = ir[:ir.index('define void')]
                functions.append(ir[ir.index('define void'):])
                source = sources[i].decode().split('using namespace metal;')[1]
                source = re.sub(r'\[\[.*?\]\]', '', source).replace('device ', '').replace('kernel ', '')
                functions_cpp = f'extern "C" void reference{i}(void*, uint4*, uint, uint, uint);\n'
                sources[i] = functions_cpp + source.replace('.xy;', '.xy();')
                if i != 83:
                    slot, w, h, _, _ = padding.layout(i)
                    calls.append(f'check(reference{i}, fg401_pass{i}_native, {slot}, {w}, {h});')
            (folder/'ref.ll').write_text(declarations + '\n'.join(functions))
            code = PREAMBLE + '\n'.join(sources.values()) + DRIVER.replace('@CLEARS@', '\n'.join(calls))
            (folder/'main.cpp').write_text(code)
            subprocess.run(['clang++', '-std=c++17', '-O2', '-ffp-contract=off', '-Wno-override-module',
                            'ref.ll', 'main.cpp', '-o', 'check'], cwd=folder, check=True)
            subprocess.run([folder/'check'], check=True)

    def test_files(self):
        with tempfile.TemporaryDirectory() as name:
            dest = Path(name)
            self.assertEqual(set(padding.generate(dest)), set(self.raw))
            path = dest / 'loops/83.metal'
            path.write_text(path.read_text().replace('features[18]', 'features[17]'))
            with self.assertRaises(ValueError):
                padding.verify(dest)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                padding.verify(dest)


PREAMBLE = """
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstring>
#include <vector>
#include <cstdio>
using std::min;
using std::max;
using std::clamp;
using std::floor;
using uint = unsigned;
using half = _Float16;
struct uint3 { uint x,y,z; };
struct uint2 { uint x,y; uint2(uint n=0): x(n), y(n) {} uint2(uint a,uint b): x(a), y(b) {} };
struct uint4 { uint x,y,z,w; uint4(uint a=0,uint b=0,uint c=0,uint d=0): x(a),y(b),z(c),w(d) {}
    uint2 xy() const { return {x,y}; }
};
"""

DRIVER = """
template<class T>
void check(void (*ref)(void*, uint4*, uint, uint, uint), void (*msl)(T*, const uint4*, uint),
           uint slot, uint w, uint h) {
    uint4 constants[92]{};
    std::vector<T> a(22173616 / sizeof(T));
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
int main() {
    @CLEARS@
    std::vector<half> a(22173616 / 2);
    uint seed = 43;
    for (auto& h : a) {
        seed = 1664525u * seed + 1013904223u;
        h = half((int(seed >> 16) - 32768) / 8192.0f);
    }
    auto b = a;
    uint4 constants[92]{};
    for (auto shape : {uint4{480,288,0,0}, uint4{430,180,0,0}, uint4{8,5,0,0}}) {
        constants[1] = constants[39] = shape;
        constants[38] = {shape.x/2, (shape.y+1)/2, 0, 0};
        for (uint y=0; y<=288; ++y)
        for (uint x=0; x<=480; ++x) {
            reference83(a.data(), constants, x,y,0);
            fg401_pass83_native(b.data(), constants, {x,y,0});
            for (auto start : {6237456u, 9611568u}) {
                uint width = start == 6237456u ? 4u : 32u;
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
