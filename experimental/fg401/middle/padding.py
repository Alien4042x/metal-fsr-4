"""Generate 18 border clears, flow refinement and 8 weight reads for FG 4.0.1."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need
from tail.odd import THREADS, digest

ROOT = OUT / 'middle'
TEMPLATE = HERE / 'tail/padding.metal'
# u0 byte offsets in tensor order, starting at b1[51].
BASES = {
    107: 9202736, 109: 11049776, 111: 14665904, 113: 19138864, 114: 5032080,
    116: 6150320, 118: 8561072, 120: 6150320, 122: 7073840, 125: 6150320,
    128: 7073840, 131: 6150320, 134: 7073840, 137: 6150320, 140: 7073840,
    143: 6150320, 146: 7073840, 148: 9484592,
}
PREFETCH = {i: 10004096 + n * 41728 for n, i in enumerate(range(123, 145, 3))}
PSOS = tuple(sorted((*BASES, 112, *PREFETCH)))
MANIFEST_PIN = '9f20b84301472e13479c7201d2172629f373d6990e8ad5ac3d0e491b48e280d1'
METAL_PIN = 'f183056d20448a32994c7c1e40a3111d19124b3548a901220b5f33f564dd6fd4'


def raw_shaders():
    rows = re.findall(r'\{(\d+), "([a-f0-9]{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and digest(''.join(rows[i][1] for i in PSOS).encode()) == MANIFEST_PIN,
         'unexpected middle padding manifest')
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
                need(i not in result and len(blob) == int(rows[i][0]), f'invalid middle PSO {i}')
                result[i] = blob
    need(result.keys() == set(PSOS), 'incomplete middle padding set')
    return result


def layout(i):
    """Return slot, padded width/height, bytes per pixel, and store offsets."""
    need(i in BASES, f'not a border clear: {i}')
    if i == 107:
        w, h, size, planes = 130, 74, 32, 6
    elif i == 109:
        w, h, size, planes = 258, 146, 32, 3
    elif i in (111, 113, 114, 148):
        w, h, size, planes = 482, 290, {113: 64, 114: 8}.get(i, 32), 1
    elif i in (116, 118, 146):
        w, h, size, planes = 258, 146, 64, 1
    else:
        w, h, size, planes = 130, 74, 32, 3
    offsets = [BASES[i] + p * w * h * size + lane
               for p in range(planes) for lane in range(0, size, 16)]
    return 51 + tuple(BASES).index(i), w, h, size, offsets


def padding(i):
    slot, width, height, size, offsets = layout(i)
    unit = min(size, 16)
    vector = f'uint{unit // 4}'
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
    if (i < 10416u) keepAlive[lane] = weights[{PREFETCH[i]}u / 4u + i];
}}
"""


# As in pass 83, each horizontal interpolation is rounded to half before the
# vertical interpolation. Pass 112 consumes full-resolution residuals directly.
RESAMPLE = """#include <metal_stdlib>
using namespace metal;

inline half fg401_lerp112(half a, half b, float t) {
    return half((float(b) - float(a)) * t + float(a));
}

inline half fg401_sample112(device const half* src, uint left, uint right, uint top, uint bottom,
                           float fx, float fy) {
    half a = fg401_lerp112(src[top + left], src[top + right], fx);
    half b = fg401_lerp112(src[bottom + left], src[bottom + right], fx);
    return fg401_lerp112(a, b, fy);
}

kernel void fg401_pass112_native(
    device half *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
    if (gid.x >= 480u || gid.y >= 288u || gid.z >= 32u) return;
    const uint pixel = (gid.y + 1u) * 482u + gid.x + 1u;
    device half* flowOut = scratch + 5032080u / 2u + pixel * 4u + gid.z;
    device half* features = scratch + 19138864u / 2u + pixel * 32u + gid.z;
    if (gid.x >= constants[54].x || gid.y >= constants[54].y) {
        for (uint c = 0; c < 4; ++c) flowOut[c] = half(0);
        for (uint c = 0; c < 32; ++c) features[c] = half(0);
        return;
    }

    const device half* flowIn = scratch + 6237456u / 2u + pixel * 4u + gid.z;
    const device half* update = scratch + 14665904u / 2u + pixel * 16u + gid.z;
    half flow[4];
    for (uint c = 0; c < 4; ++c)
        flow[c] = update[c] + flowIn[c];

    // Warp two sets of nine channels. Preserve the DXIL normalization sequence.
    const int xmax = int(constants[53].x) - 1;
    const int ymax = int(constants[53].y) - 1;
    for (uint side = 0; side < 2; ++side) {
        const float u = ((float(flow[side * 2]) + float(gid.x)) * 2.0f / float(xmax)) * (float(xmax) * 0.5f);
        const float v = ((float(flow[side * 2 + 1]) + float(gid.y)) * 2.0f / float(ymax)) * (float(ymax) * 0.5f);
        const int ix = int(floor(u)), iy = int(floor(v));
        const uint left = uint(clamp(ix, 0, xmax) + 1) * 18u;
        const uint right = uint(clamp(ix + 1, 0, xmax) + 1) * 18u;
        const uint top = uint(clamp(iy, 0, ymax) + 1) * 8676u;
        const uint bottom = uint(clamp(iy + 1, 0, ymax) + 1) * 8676u;
        for (uint c = 0; c < 9; ++c) {
            const uint channel = c < 3 ? 3u * side + c : 6u * side + c + 3u;
            features[channel] = fg401_sample112(scratch + channel, left, right, top, bottom,
                                                u - floor(u), v - floor(v));
        }
    }
    features[18] = half(0.5f);
    for (uint c = 4; c < 13; ++c) features[15 + c] = update[c];
    for (uint c = 0; c < 4; ++c) {
        flowOut[c] = flow[c];
        features[28 + c] = flow[c];
    }
}
"""


def programs():
    sources = {}
    for i in PSOS:
        source = RESAMPLE if i == 112 else prefetch(i) if i in PREFETCH else padding(i)
        sources[i] = source.encode()
    hashes = {i: digest(code) for i, code in sources.items()}
    need(digest(''.join(hashes.values()).encode()) == METAL_PIN, 'unexpected middle non-matrix code')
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
    print(f'Verified {len(PSOS)} middle non-matrix shaders')
