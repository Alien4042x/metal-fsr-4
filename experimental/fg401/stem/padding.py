"""Generate 24 border clears, two resampling passes and 8 weight reads for FG 4.0.1."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need
from tail.odd import THREADS, digest

ROOT = OUT / 'stem'
TEMPLATE = HERE / 'tail/padding.metal'
# Byte offsets in u0. Passes 9 and 17 both address the original 18-channel tensor.
BASES = {
    3: 5032080, 5: 7442832, 7: 5032080, 9: 0, 11: 5032080, 13: 7442832,
    15: 5032080, 17: 0, 19: 5032080, 21: 5378400, 23: 5859936, 25: 5032080,
    27: 5293200, 30: 5032080, 33: 5293200, 36: 5032080, 39: 5293200,
    42: 5032080, 45: 5293200, 48: 5032080, 51: 5293200, 53: 5774736,
    55: 6082576, 56: 8493328,
}
PREFETCH = {i: 430592 + n * 664320 for n, i in enumerate(range(28, 50, 3))}
PSOS = tuple(sorted((*BASES, 18, 54, *PREFETCH)))
MANIFEST_PIN = 'c61821e75f2d880cf8a18e1c39c6fb0ad8f6de9ae42ffc752f1e9000e1afc83c'
METAL_PIN = '1a5947a45254a18529dba9197652347ee872d76a29845200a571ad523b835fb7'


def threads(i):
    need(i in PSOS, f'unknown stem PSO {i}')
    return (8, 8, 1) if i == 18 else THREADS


def raw_shaders():
    rows = re.findall(r'\{(\d+), "([a-f0-9]{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and digest(''.join(rows[i][1] for i in PSOS).encode()) == MANIFEST_PIN,
         'unexpected stem padding manifest')
    ids = {rows[i][1]: i for i in PSOS}
    sizes = {int(rows[i][0]) for i in PSOS}
    provider = (SDK / FG).read_bytes()
    need(digest(provider) == SPECS['provider_sha256'], 'unexpected FG provider')
    result = {}
    for hit in re.finditer(b'DXBC', provider):
        blob = dxbc_at(provider, hit.start())
        if blob and len(blob) in sizes:
            i = ids.get(digest(blob))
            if i is not None:
                need(i not in result and len(blob) == int(rows[i][0]), f'invalid stem PSO {i}')
                result[i] = blob
    need(result.keys() == set(PSOS), 'incomplete stem padding set')
    return result


def layout(i):
    """Return slot, padded width/height, bytes per pixel, and store offsets."""
    need(i in BASES, f'not a border clear: {i}')
    slot = 1 if i in (9, 17) else 2 + tuple(BASES).index(i)
    if i in (9, 17, 56):
        w, h, size, planes = 482, 290, 8 if i == 56 else 36, 1
    elif i < 17:
        w, h, size, planes = 258, 146, 32, 2
    elif i in (19, 53):
        w, h, size, planes = 130, 74, 36 if i == 19 else 32, 1
    elif i in (21, 23, 51):
        w, h, size, planes = 66, 38, 32, 6
    elif i == 55:
        w, h, size, planes = 258, 146, 64, 1
    else:
        w, h, size, planes = 34, 20, 32, 12
    # DXIL uses three 12-byte stores per 18-channel pixel.
    offsets = [BASES[i] + p * w * h * size + lane
               for p in range(planes) for lane in range(0, size, 12 if size == 36 else 16)]
    return slot, w, h, size, offsets


def padding(i):
    slot, width, height, size, offsets = layout(i)
    # uint3 strides by 16 bytes in Metal. Store each word of these triples separately.
    if size == 36:
        offsets = [base + n for base in offsets for n in (0, 4, 8)]
    unit = 4 if size == 36 else min(size, 16)
    vector = 'uint' if unit == 4 else f'uint{unit // 4}'
    stores = '\n    '.join(f'scratch[(offset + {base}u) / {unit}u] = {vector}(0);' for base in offsets)
    params = dict(ID=i, SLOT=slot, MAX_X=width - 1, MAX_Y=height - 1, ROW=width * size,
                  SIZE=size, BASE=offsets[0], STORES=stores)
    template = TEMPLATE.read_text().replace('device uint4 *scratch', f'device {vector} *scratch')
    return re.sub(r'@(\w+)@', lambda m: str(params[m[1]]), template)


def prefetch(i):
    # DXIL writes each t0 word to the lane's entry in groupshared KEEP_ALIVE.
    # No global store or constant buffer is present in any of these eight PSOs.
    return f"""#include <metal_stdlib>
using namespace metal;

kernel void fg401_pass{i}_native(
    device const uint *weights [[buffer(1)]],
    uint i [[thread_position_in_grid]],
    uint lane [[thread_index_in_threadgroup]])
{{
    volatile threadgroup uint keepAlive[32];
    if (i < 166080u) keepAlive[lane] = weights[{PREFETCH[i]}u / 4u + i];
}}
"""


SAMPLE = """#include <metal_stdlib>
using namespace metal;

inline half fg401_lerp@ID@(half a, half b, float t) {
    return half((float(b) - float(a)) * t + float(a));
}

inline half fg401_sample@ID@(device const half* src, uint left, uint right, uint top, uint bottom,
                           float fx, float fy) {
    half a = fg401_lerp@ID@(src[top + left], src[top + right], fx);
    half b = fg401_lerp@ID@(src[bottom + left], src[bottom + right], fx);
    return fg401_lerp@ID@(a, b, fy);
}

inline half fg401_resize@ID@(device const half* src, uint x, uint y, uint w, uint h,
                             float scale, uint channels, uint stride) {
    const float u = max((float(x) + 0.5f) * scale - 0.5f, 0.0f);
    const float v = max((float(y) + 0.5f) * scale - 0.5f, 0.0f);
    const uint x0 = min(uint(floor(u)), w - 1u);
    const uint y0 = min(uint(floor(v)), h - 1u);
    const uint x1 = min(x0 + 1u, w - 1u);
    const uint y1 = min(y0 + 1u, h - 1u);
    return fg401_sample@ID@(src, (x0 + 1u) * channels, (x1 + 1u) * channels,
                          (y0 + 1u) * stride, (y1 + 1u) * stride,
                          clamp(u - float(x0), 0.0f, 1.0f), clamp(v - float(y0), 0.0f, 1.0f));
}

"""

DOWNSAMPLE = """kernel void fg401_pass18_native(
    device half *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
    if (gid.x >= constants[10].x || gid.y >= constants[10].y) return;
    device half* out = scratch + 5032080u / 2u + ((gid.y + 1u) * 130u + gid.x + 1u) * 18u + gid.z;
    for (uint c = 0; c < 18; ++c)
        out[c] = fg401_resize18(scratch + c, gid.x, gid.y, constants[1].x, constants[1].y,
                                4.0f, 18u, 8676u);
}
"""

RESAMPLE = """kernel void fg401_pass54_native(
    device half *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
    if (gid.x >= 240u || gid.y >= 144u || gid.z >= 32u) return;
    device half* features = scratch + 6082576u / 2u + ((gid.y + 1u) * 258u + gid.x + 1u) * 32u + gid.z;
    device half* flowOut = scratch + 8493328u / 2u + ((2u*gid.y + 1u) * 482u + 2u*gid.x + 1u) * 4u
                           + 2u*gid.z;
    if (gid.x >= constants[24].x || gid.y >= constants[24].y) {
        for (uint row = 0; row < 2; ++row)
            for (uint c = 0; c < 8; ++c) flowOut[row * 1928u + c] = half(0);
        for (uint c = 0; c < 32; ++c) features[c] = half(0);
        return;
    }

    // One thread writes a 2x2 block of flow and reduces its warped features.
    // Keep the original scan order and round each addition to half.
    half sum[32];
    const int xmax = int(constants[1].x) - 1;
    const int ymax = int(constants[1].y) - 1;
    for (uint p = 0; p < 4; ++p) {
        const uint x = 2u * gid.x + (p & 1u);
        const uint y = 2u * gid.y + (p >> 1u);
        device half* flow = flowOut + (p >> 1u) * 1928u + (p & 1u) * 4u;
        half up[13];
        for (uint c = 0; c < 13; ++c) {
            up[c] = fg401_resize54(scratch + 5774736u / 2u + c, x, y, constants[23].x,
                                   constants[23].y, 0.25f, 16u, 2080u);
            const uint channel = c < 4 ? 28u + c : 15u + c;
            sum[channel] = p == 0 ? up[c] : sum[channel] + up[c];
        }

        for (uint side = 0; side < 2; ++side) {
            const half dx = up[side * 2] * half(4);
            const half dy = up[side * 2 + 1] * half(4);
            flow[side * 2] = dx;
            flow[side * 2 + 1] = dy;
            const float u = ((float(dx) + float(x)) * 2.0f / float(xmax)) * (float(xmax) * 0.5f);
            const float v = ((float(dy) + float(y)) * 2.0f / float(ymax)) * (float(ymax) * 0.5f);
            const int ix = int(floor(u)), iy = int(floor(v));
            const uint left = uint(clamp(ix, 0, xmax) + 1) * 18u;
            const uint right = uint(clamp(ix + 1, 0, xmax) + 1) * 18u;
            const uint top = uint(clamp(iy, 0, ymax) + 1) * 8676u;
            const uint bottom = uint(clamp(iy + 1, 0, ymax) + 1) * 8676u;
            for (uint c = 0; c < 9; ++c) {
                const uint channel = c < 3 ? 3u * side + c : 6u * side + c + 3u;
                const half value = fg401_sample54(scratch + channel, left, right, top, bottom,
                                                  u - floor(u), v - floor(v));
                sum[channel] = p == 0 ? value : sum[channel] + value;
            }
        }
    }
    for (uint c = 0; c < 32; ++c)
        features[c] = c == 18 ? half(0.5f) : sum[c] * half(c < 28 ? 0.25f : 0.5f);
}
"""


def programs():
    sources = {}
    for i in PSOS:
        if i in (18, 54):
            source = SAMPLE.replace('@ID@', str(i)) + (DOWNSAMPLE if i == 18 else RESAMPLE)
        else:
            source = prefetch(i) if i in PREFETCH else padding(i)
        sources[i] = source.encode()
    hashes = {i: digest(code) for i, code in sources.items()}
    need(digest(''.join(hashes.values()).encode()) == METAL_PIN, 'unexpected stem non-matrix code')
    return sources, hashes


def verify(dest=ROOT):
    _, hashes = programs()
    for i, sha in hashes.items():
        checked(dest / 'loops' / f'{i}.metal', sha)
    return hashes


def generate(dest: Path):
    raw_shaders()
    sources, _ = programs()
    (dest / 'loops').mkdir(parents=True, exist_ok=True)
    for i, code in sources.items():
        (dest / 'loops' / f'{i}.metal').write_bytes(code)
    return verify(dest)


if __name__ == '__main__':
    generate(ROOT)
    print(f'Verified {len(PSOS)} stem non-matrix shaders')
