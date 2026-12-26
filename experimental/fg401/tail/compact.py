"""Specialize the stem variant on the pinned M4 Pro, preserving E4M3 rounding."""
from hashlib import sha256
import re
import struct
from stem import output, skip
from probe import need, checked
import accumulate
import residual


def lookup():
    # A finite E4M3 value is exactly representable in half. Both NaNs decode
    # to the same positive quiet NaN, while each zero keeps its original sign.
    values = []
    for b in range(256):
        exp, mantissa = divmod(b & 127, 8)
        f = (8 + mantissa)*2**(exp-10) if exp else mantissa/512
        bits = int.from_bytes(struct.pack('<e', -f if b & 128 else f), 'little')
        values.append(str(0x7e00 if (b & 127) == 127 else bits))
    return 'constant ushort fp8_lut[256]={' + ','.join(values) + '};\n'


# Round FP32 directly to an E4M3 grid value for the next half MMA. The
# tie-to-even bias works for normals. Subnormals are on a uniform 2^-9 grid.
QUANTIZE = """static inline half fg401_activation(uchar b) {return as_type<half>(fp8_lut[b]);}
static inline half quantize_e4m3(float value) {
    uint bits=as_type<uint>(value);
    uint mag=bits & 0x7fffffffu;
    uint normal=min(0x43e00000u,(mag+0x7ffffu+((mag>>20u)&1u))&0xfff00000u);
    float small=as_type<float>(min(mag,0x3c800000u));
    uint sub=as_type<uint>(rint(small*512.f)*(1.f/512.f));
    uint rounded=mag<0x3c800000u ? sub : normal;
    return mag>=0x7f800000u ? half(NAN) : half(as_type<float>((bits&0x80000000u)|rounded));
}
"""


def convert(p, src):
    if p in residual.PASSES:
        need(sha256(src.encode()).hexdigest() == residual.PINS[p], 'wrong E4M3 source')
        return (src[:src.index('kernel void')] + lookup() + QUANTIZE +
                '\n'.join(residual.body(residual.layout(p), compact=True)) + '\n')
    module = output if p in output.PASSES else skip
    # convert authenticates the exact matrix program before changing the stores.
    new = module.convert(p, src)
    prefix = src.partition('    do {\n')[0]
    need(new.startswith(prefix), 'changed accumulator prefix')
    reads = re.findall(r'v\d+ = local_10\[(\d+)u\];', prefix)
    order = tuple(map(int, reads[::8]))
    need(len(reads) == 8*len(order) and len(order) == src.count('simdgroup_load(c00,'),
         'wrong accumulator count')
    return accumulate.keep_chains(p, new, order)


def generate(folder, verify=False):
    target = folder / 'compact'
    if not verify:
        target.mkdir(exist_ok=True)
    for p in (*output.PASSES, *skip.PASSES, *residual.PASSES):
        name = f'{p}.metal'
        data = convert(p, (folder/'matrix'/name).read_text()).encode()
        if not verify:
            (target/name).write_bytes(data)
        checked(target/name, sha256(data).hexdigest())
