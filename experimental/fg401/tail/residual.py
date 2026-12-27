"""Lower twelve pinned residual blocks without threadgroup staging."""
from pathlib import Path
from hashlib import sha256
if __package__:
    from .activation import DECODE
else:
    from activation import DECODE

PINS = {
    158: "ae6a3ca7ca86b31fd7e78e7396c78f6e6494eeb899b758fea84ed027b29bd847",
    160: "ecf175bc29a432a64cda37dc24543c3b385005d6d7898ff3191e9d332c80fa3c",
    162: "28db5b61efd7dec1de7dfb2d3ef4d963c837f672b62626ebbfe1ef0d41125c72",
    164: "b698dff43223532455ecf0a0f92ea62a0f9551487e9f588870a622be4d31db2e",
    168: "bb4ec463f0e1e9bc4b7ed8071e636a1c10ff813ef00fb2200546771ad892a9b5",
    170: "f38504070ac5f118bc0b4c82da38edcd468a4f2fbdf16ef59a125c801afa1ea8",
    172: "5f4ffe4647edcc3bdfa67f2ab9841e3b16594ee2492b6748ffe157cbff88aebd",
    174: "c20ccaaa471c27d2e9f612332dc058e3f970f80afa65215de40a5c0222426739",
    178: "8a03c9b0089915c32b184a19152c49ea38fa077615a69f957463c1605f010b7b",
    180: "d9068c1c55e396db476c3a40a2d83e616199622ddf0a02e9fa6cf64df308801b",
    182: "6880fb610852c9eacc99e958943448f009b9a7237570495739221b1532f40616",
    184: "1c329f3737b4695552f6760ecc7e4aa3fbfc98755510f053e1dd453c2ea5fbca",
}
PASSES = tuple(PINS)


def layout(p):
    if p not in PINS:
        raise ValueError(f'not a residual pass: {p}')
    group = (p - 158) // 10
    i = (p - 158) % 10 // 2
    width = 4 if group == 1 else 3
    base = (10385664, 10447360, 10592384)[group]
    step = 26496 if width == 4 else 12288
    src, dst = (6292992, 8555136) if width == 4 else (0, 6292992)
    # The last set starts with a high-to-low transfer at PSO 178.
    if (i % 2 == 1) != (group == 2):
        src, dst = dst, src
    if p == 178:
        src = 8555136  # Reads the 176 output instead of the usual high plane.
    return dict(PASS=p, WIDTH=width, SHAPE=75+(p-158)//2, WEIGHTS=base+step*i,
                PITCH=4128 if width == 4 else 7712, PLANE=565536 if width == 4 else 2097664,
                SRC=src, DST=dst)


TILES = ((0, 0), (0, 1), (1, 0), (1, 1))


def body(shape, compact=False, *, reuse=False):
    """Emit named fragments. Avoid indexing arrays of matrix structs on M4 Pro."""
    if reuse and not compact:
        raise ValueError('skip reuse requires compact activation decoding')
    width = shape['WIDTH']
    decode = 'float(fg401_activation(src[pitch+16+off]))' if compact else 'fg401_decode_fp8(src[pitch+16+off])'
    conv = width - 2
    kernel = shape['WEIGHTS']
    first_bias = kernel + conv*conv*9*256
    expand = first_bias + 128
    expand_bias = expand + 2*width*width*256
    reduce = expand_bias + 128*width
    reduce_bias = reduce + 2*width*width*256
    yield f"""kernel void fg401_pass{shape['PASS']}_native(
    device uchar *scratch [[buffer(0)]],
    device const float *bias [[buffer(1)]],
    device const uint4 *constants [[buffer(2)]],
    device const half *decoded [[buffer(3)]],
    uint3 gid [[threadgroup_position_in_grid]],
    uint lane [[thread_index_in_simdgroup]]) {{
    // M4 Pro fragment coordinates from experimental/mlx-fragment-store/block.metal.
    // Adapted from MLX BaseMMAFrag<T,8,8>::get_coord. Copyright © 2024 Apple Inc.
    // MIT license, see experimental/mlx-fragment-store/LICENSE-MLX.txt.
    const uint row=((lane>>2)&4)+((lane>>1)&3);
    const uint col=((lane>>2)&2)*2+(lane&1)*2;
    constexpr uint pitch={shape['PITCH']}, plane={shape['PLANE']};
    const uint origin=gid.y*pitch + gid.x*256;
    device const uchar *src=scratch+{shape['SRC']}+origin;
    device uchar *dst=scratch+{shape['DST']}+origin+pitch+16;
    const uint2 extent=constants[{shape['SHAPE']}].xy;
    simdgroup_half8x8 a0, a1;
    simdgroup_float8x8 c00, c01, c10, c11;"""

    def elements():
        for r, c in TILES:
            for e in range(2):
                suffix = f'{r}{c}.thread_elements()[{e}]'
                yield suffix, r*8, c*8+e

    def init(offset):
        for suffix, r, _ in elements():
            yield f'    c{suffix}=bias[{offset//4+r}+row];'

    def load(name, addr):
        for suffix, r, x in elements():
            yield f'    {name}{suffix}=fg401_activation(src[{addr}+({x}+col)*16+{r}+row]);'

    def mma(offset, name):
        for k in range(2):
            for r in range(2):
                yield f'    simdgroup_load(a{r}, decoded+{offset+r*128+k*8}, 16);'
            for r, c in TILES:
                yield f'    simdgroup_multiply_accumulate(c{r}{c},a{r},{name}{k}{c},c{r}{c});'

    def declare(name):
        yield '    simdgroup_half8x8 ' + ', '.join(f'{name}{r}{c}' for r, c in TILES) + ';'

    def quantize(name, relu):
        yield from declare(name)
        for suffix, _, _ in elements():
            value = f'max(c{suffix},0.f)' if relu else f'c{suffix}'
            if compact:
                yield f'    {name}{suffix}=quantize_e4m3({value});'
            else:
                yield f'    {name}{suffix}=fg401_activation(fg401_encode_fp8({value},true));'

    # Only the leading tiles use the spatial filter. Preserve tap order,
    # input-channel order and both K steps for each 16x16 matrix.
    yield from declare('b')
    for i in range(conv):
        yield from init(first_bias+64*i)
        for k in range(9):
            for j in range(conv):
                yield from load('b', f'{j}*plane+{k//3}*pitch+{k%3*16}')
                yield from mma(kernel+((i*conv+j)*9+k)*256, 'b')
        yield from quantize(f'x{i}', False)
    for i in range(conv, width):
        yield from declare(f'x{i}')
        yield from load(f'x{i}', f'{i}*plane+pitch+16')
    for i in range(2*width):
        yield from init(expand_bias+64*i)
        for j in range(width):
            yield from mma(expand+(i*width+j)*256, f'x{j}')
        yield from quantize(f'h{i}', True)
    for i in range(width):
        yield from init(reduce_bias+64*i)
        for j in range(2*width):
            yield from mma(reduce+(i*2*width+j)*256, f'h{j}')
        # Only tiles past the convolution still hold the raw center in x.
        # The leading tiles must reload it for the skip connection.
        for suffix, r, x in elements():
            saved = f'float(x{i}{suffix})' if reuse and i >= conv else decode
            yield f'''    {{
        const uint dx={x}+col, off={i}*plane+dx*16+{r}+row;
        float v={saved}+c{suffix};
        if (gid.x*16+dx>=extent.x || gid.y>=extent.y) v=0.f;
        dst[off]=uchar(fg401_canonical(fg401_encode_fp8(v,true)));
    }}'''
    yield '}'


def convert(p, src):
    if sha256(src.encode()).hexdigest() != PINS.get(p):
        raise ValueError(f'unknown matrix input for PSO {p}')
    return src[:src.index('kernel void')] + DECODE + '\n'.join(body(layout(p))) + '\n'
