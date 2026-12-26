"""Generate FG 4.0.1 border clears and the intervening flow resampling pass."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need
from tail.odd import THREADS, digest

ROOT = OUT / 'front'
TEMPLATE = HERE / 'tail/padding.metal'
PSOS = (*range(58, 81, 2), 82, 83, 84, 85, 87, 89)
# Byte offsets in u0. PSO 83 reads and writes several tensors.
BASES = dict(zip((*range(58, 81, 2), 82, 84, 85, 87, 89), (
    9611568, 5032080, 6263440, 5032080, 5674128, 5032080, 5674128, 5032080,
    5674128, 5032080, 5674128, 6316176, 5032080, 9611568, 6237456, 18557488, 7355696,
)))
MANIFEST_PIN = 'a1345d7853c118a672e0237d09fed87a2df64785f040323202e918b1c700f942'
METAL_PIN = '5b2582eb83fad1d5b918c69546d7c3f5bebc7b3884fb8d9099e1c17c11536fc4'


def raw_shaders():
    rows = re.findall(r'\{(\d+), "([a-f0-9]{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and digest(''.join(rows[i][1] for i in PSOS).encode()) == MANIFEST_PIN,
         'unexpected front padding manifest')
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
                need(i not in result and len(blob) == int(rows[i][0]), f'invalid front PSO {i}')
                result[i] = blob
    need(result.keys() == set(PSOS), 'incomplete front padding set')
    return result


def layout(i):
    """Return slot, padded width/height, bytes per pixel, and store offsets."""
    need(i in BASES, f'not a border clear: {i}')
    if i in (58, 60, 80):
        w, h, size, planes = 130, 74, 32, 4
    elif i <= 78:
        w, h, size, planes = 66, 38, 32, 8
    elif i in (84, 85):
        w, h, size, planes = 482, 290, 64 if i == 84 else 8, 1
    else:
        w, h, size, planes = 258, 146, 32, 1 if i == 82 else 3
    offsets = [BASES[i] + p * w * h * size + lane
               for p in range(planes) for lane in range(0, size, 16)]
    return 26 + tuple(BASES).index(i), w, h, size, offsets


def padding(i):
    slot, width, height, size, offsets = layout(i)
    unit = min(size, 16)
    vector = f'uint{unit // 4}'
    stores = '\n    '.join(f'scratch[(offset + {base}u) / {unit}u] = {vector}(0);' for base in offsets)
    params = dict(ID=i, SLOT=slot, MAX_X=width - 1, MAX_Y=height - 1, ROW=width * size,
                  SIZE=size, BASE=offsets[0], STORES=stores)
    template = TEMPLATE.read_text().replace('device uint4 *scratch', f'device {vector} *scratch')
    return re.sub(r'@(\w+)@', lambda m: str(params[m[1]]), template)


# The original shader interpolates horizontally in float, rounds to half and then
# repeats vertically. All scratch indices below are half elements, not bytes.
RESAMPLE = """#include <metal_stdlib>
using namespace metal;

inline half fg401_lerp83(half a, half b, float t) {
    return half((float(b) - float(a)) * t + float(a));
}

inline half fg401_sample83(device const half* src, uint left, uint right, uint top, uint bottom,
                           float fx, float fy) {
    half a = fg401_lerp83(src[top + left], src[top + right], fx);
    half b = fg401_lerp83(src[bottom + left], src[bottom + right], fx);
    return fg401_lerp83(a, b, fy);
}

kernel void fg401_pass83_native(
    device half *scratch [[buffer(0)]],
    device const uint4 *constants [[buffer(2)]],
    uint3 gid [[thread_position_in_grid]])
{
    if (gid.x >= 480u || gid.y >= 288u || gid.z >= 32u) return;
    const uint pixel = (gid.y + 1u) * 482u + gid.x + 1u;
    device half* flowOut = scratch + 6237456u / 2u + pixel * 4u + gid.z;
    device half* features = scratch + 9611568u / 2u + pixel * 32u + gid.z;
    if (gid.x >= constants[39].x || gid.y >= constants[39].y) {
        for (uint c = 0; c < 4; ++c) flowOut[c] = half(0);
        for (uint c = 0; c < 32; ++c) features[c] = half(0);
        return;
    }

    // Upsample 13 channels at pixel centers from the 258 x 146 padded tensor.
    const float x = max((float(gid.x) + 0.5f) * 0.5f - 0.5f, 0.0f);
    const float y = max((float(gid.y) + 0.5f) * 0.5f - 0.5f, 0.0f);
    const uint x0 = min(uint(floor(x)), constants[38].x - 1u);
    const uint y0 = min(uint(floor(y)), constants[38].y - 1u);
    const uint x1 = min(x0 + 1u, constants[38].x - 1u);
    const uint y1 = min(y0 + 1u, constants[38].y - 1u);
    const float fx = clamp(x - float(x0), 0.0f, 1.0f);
    const float fy = clamp(y - float(y0), 0.0f, 1.0f);
    half up[13];
    for (uint c = 0; c < 13; ++c)
        up[c] = fg401_sample83(scratch + 5032080u / 2u + c, (x0 + 1u) * 16u, (x1 + 1u) * 16u,
                               (y0 + 1u) * 4128u, (y1 + 1u) * 4128u, fx, fy);

    const device half* flowIn = scratch + 8493328u / 2u + pixel * 4u + gid.z;
    half flow[4];
    for (uint c = 0; c < 4; ++c)
        flow[c] = flowIn[c] + half(2) * up[c];

    // Warp two sets of nine channels. Preserve the DXIL normalization sequence.
    const int xmax = int(constants[1].x) - 1;
    const int ymax = int(constants[1].y) - 1;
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
            features[channel] = fg401_sample83(scratch + channel, left, right, top, bottom,
                                                u - floor(u), v - floor(v));
        }
    }
    features[18] = half(0.5f);
    for (uint c = 4; c < 13; ++c) features[15 + c] = up[c];
    for (uint c = 0; c < 4; ++c) {
        flowOut[c] = flow[c];
        features[28 + c] = flow[c];
    }
}
"""


def programs():
    sources = {i: (RESAMPLE if i == 83 else padding(i)).encode() for i in PSOS}
    hashes = {i: digest(code) for i, code in sources.items()}
    need(digest(''.join(hashes.values()).encode()) == METAL_PIN, 'unexpected front padding code')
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
    print(f'Verified {len(PSOS)} front padding and resampling shaders')
