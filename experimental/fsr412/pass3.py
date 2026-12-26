"""Specialize the pinned 2160-bucket Lite pass 3 for Apple 32-lane SIMD groups."""
from hashlib import sha256


# Match the unmodified SPIRV-Cross output. The two profiles share the entire
# layout, but not the convolution shift or the residual quantization scales.
PROFILES = {
    '7ee3df8f3d468775': ('b3ad6cf83c85281875e148c947ab8c4ffcc177644f5b0dc6f749a1b03bbdc79b', 8, 32),
    'c16f2ba14b8dc513': ('a46a9b5b038380c677c129343be650e5887b9c86e123bf80273dcafdf36fc905', 9, 16),
}


HEADER = """#include <metal_stdlib>
#include <metal_simdgroup_matrix>
using namespace metal;

inline simdgroup_half8x8 half_pair(half2 v) {
    simdgroup_half8x8 m;
    m.thread_elements()[0] = v.x;
    m.thread_elements()[1] = v.y;
    return m;
}

inline float2 pair_value(simdgroup_float8x8 m) {
    return float2(m.thread_elements()[0], m.thread_elements()[1]);
}

inline simdgroup_float8x8 initial(float2 v) {
    simdgroup_float8x8 m;
    m.thread_elements()[0] = v.x;
    m.thread_elements()[1] = v.y;
    return m;
}

inline float2 quantize(float2 v, float lower = -128.f) {
    return clamp(rint(v), lower, 127.f);
}

kernel void fsr4_model_v07_fp8_no_scale_pass3(device char2* ScratchBuffer [[buffer(0)]], device const char* InitializerBuffer [[buffer(1)]], constant uint4* CsTensorSizes [[buffer(2)]], uint2 group [[threadgroup_position_in_grid]], uint simd [[simdgroup_index_in_threadgroup]], uint lane [[thread_index_in_simdgroup]]) {
    // Keep the 64 x 1 dispatch. Each SIMD group covers 4 strips of 8 pixels.
    const uint first = group.x * 64 + simd * 32;
    const uint2 extent = min(CsTensorSizes[4].xy, uint2(960, 540));
    if (first >= extent.x || group.y >= extent.y) return;

    // Apple fragment layout, as in experimental/mlx-fragment-store/block.metal.
    // Adapted from MLX BaseMMAFrag<T,8,8>::get_coord. Copyright © 2024 Apple Inc.
    // MIT license, see experimental/mlx-fragment-store/LICENSE-MLX.txt.
    const uint row = ((lane >> 2) & 4) + ((lane >> 1) & 3);
    const uint col = ((lane >> 2) & 2) * 2 + (lane & 1) * 2;
    const uint x = first + row;
    // Scratch addresses count signed channel pairs. Tensor borders are one
    // pixel wide. A partial strip can read padding within the 960 x 540 bucket.
    device const char2* src = ScratchBuffer + (group.y * 962 + x) * 8 + col / 2;
    device const char2* center = src + (962 + 1) * 8;
    device const char2* upper = center + 8342464 / 2;
    const uint out = ((group.y * 2 + 1) * 1922 + x * 2 + 1) * 8 + col / 2;
    device const char2* skip = ScratchBuffer + 33273664 / 2 + out;
    device char2* dst = ScratchBuffer + 66547328 / 2 + out;
    device const int2* bias = reinterpret_cast<device const int2*>(InitializerBuffer) + col / 2;
"""


def _body(shift, scale):
    # Keep matrices named so the compiler can hold them in registers. A is
    # pixels x channels, B is the transpose of the stored [output][input]
    # weights. Reuse each weight fragment across all 32 pixels of a SIMD group.
    strips = range(4)

    def begin(offset, outputs=2):
        for n in range(outputs):
            yield f'    const auto bias{n} = initial(float2(bias[{offset // 8 + 4*n}]));'
            for m in strips:
                yield f'    simdgroup_float8x8 c{m}{n} = bias{n};'

    def multiply(a, offset, stride, outputs=2):
        for n in range(outputs):
            base = offset + 8*n*stride
            yield '    {'
            yield f'        device const char* w = InitializerBuffer + {base} + col*{stride} + row;'
            yield f'        auto b = half_pair(half2(w[0], w[{stride}]));'
            for m in strips:
                yield f'        simdgroup_multiply_accumulate(c{m}{n}, {a}{m}, b, c{m}{n});'
            yield '    }'

    def declare(name, blocks):
        names = ', '.join(f'{name}{k}_{m}' for k in range(blocks) for m in strips)
        yield f'    simdgroup_half8x8 {names};'

    # Signed bytes are exact half operands. Even 144 * 128**2 plus the
    # largest pinned bias (1528) is < 2**24, so all FP32 sums are integers.
    # rint after division by 2**shift matches the signed ties-to-even shift.
    yield '    // 3x3 convolution on the low 16 channels, then concatenate the high 16.'
    yield from declare('mixed', 4)
    yield '    {'
    yield from begin(16256)
    for tap in range(9):
        for k in range(2):
            yield '    {'
            for m in strips:
                address = (tap // 3 * 962 + tap % 3 + m * 8) * 8 + k * 4
                yield f'    auto a{m} = half_pair(half2(src[{address}]));'
            yield from multiply('a', 13952 + tap * 256 + k * 8, 16)
            yield '    }'
    for n in range(2):
        for m in strips:
            yield f'    mixed{n}_{m} = half_pair(half2(quantize(pair_value(c{m}{n}) / {1 << shift}.f)));'
            yield f'    mixed{n+2}_{m} = half_pair(half2(upper[{m*64+n*4}]));'
    yield '    }'

    yield '    // 32 -> 64 channels with ReLU and ties-to-even shift by 7.'
    yield from declare('expanded', 8)
    for first in range(0, 8, 2):
        yield '    {'
        yield from begin(18432 + first * 32)
        for k in range(4):
            yield from multiply(f'mixed{k}_', 16384 + first * 256 + k * 8, 32)
        for n in range(2):
            for m in strips:
                yield f'    expanded{first+n}_{m} = half_pair(half2(quantize(pair_value(c{m}{n}) / 128.f, 0.f)));'
        yield '    }'

    yield '    // 64 -> 32 channels. Add the unfiltered center at its original scale.'
    yield from declare('reduced', 4)
    yield '    {'
    yield from begin(20736, 4)
    for k in range(8):
        yield from multiply(f'expanded{k}_', 18688 + k * 8, 64, 4)
    for n in range(4):
        base = 'center' if n < 2 else 'upper'
        for m in strips:
            residual = f'float2({base}[{m*64+n%2*4}]) * {scale / (32 if n < 2 else 16)}f'
            value = f'pair_value(c{m}{n}) / {2048 // scale}.f + {residual}'
            yield f'    reduced{n}_{m} = half_pair(half2(quantize({value})));'
    yield '    }'

    yield '    // Four 32 -> 16 projections, one for each subpixel, sharing a bias.'
    for tap in range(4):
        yield '    {'
        yield from begin(22912)
        for k in range(4):
            yield from multiply(f'reduced{k}_', 20864 + tap * 512 + k * 8, 32)
        for m in strips:
            yield f'    if (x + {8*m} < extent.x) {{'
            for n in range(2):
                address = (tap // 2 * 1922 + tap % 2 + m * 16) * 8 + n * 4
                value = f'pair_value(c{m}{n}) / 256.f + float2(skip[{address}]) * {scale / 32}f'
                yield f'        dst[{address}] = char2(quantize({value}));'
            yield '    }'
        yield '    }'
    yield '}'


def transform(source: str, key: str) -> str:
    if key not in PROFILES or sha256(source.encode()).hexdigest() != PROFILES[key][0]:
        raise ValueError(f'unknown Lite pass 3 source for {key}')
    _, shift, scale = PROFILES[key]
    return HEADER + '\n'.join(_body(shift, scale)) + '\n'
