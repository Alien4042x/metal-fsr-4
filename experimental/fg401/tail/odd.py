"""Generate the padding kernels for the pinned 4K FG 4.0.1 provider."""
import hashlib
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need

PSOS = range(155, 188, 2)
THREADS = (32, 1, 1)
ROOT = OUT / 'tail'
# Byte offsets in u0, in PSO order. PSOs 155 and 187 each use two 32-byte planes.
BASES = (25027392, 0, 6292992, 0, 6292992, 0, 6292992, 8555136, 6292992,
         8555136, 6292992, 8555136, 0, 6292992, 0, 6292992, 12585984)
MANIFEST_PIN = '270f96a99ae86cc00cffb13a8dbc8db967ca32fc06dc3fef6004a6679177d5dd'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def raw_shaders():
    rows = re.findall(r'\{(\d+), "(\w{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and digest(''.join(rows[i][1] for i in PSOS).encode()) == MANIFEST_PIN,
         'unexpected padding manifest')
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
                need(i not in result and len(blob) == int(rows[i][0]), f'invalid padding PSO {i}')
                result[i] = blob
    need(result.keys() == set(PSOS), 'incomplete padding set')
    return result


def layout(i):
    """Return slot, padded width/height, bytes per pixel, and all uint4 store offsets."""
    index = PSOS.index(i)
    if i in (155, 187):
        width, height, size, planes = 962, 542, 32, 2
    elif 167 <= i <= 175:
        width, height, size, planes = 258, 137, 16, 4
    else:
        width, height, size, planes = 482, 272, 16, 3
    stride = width * height * size
    offsets = [BASES[index] + p * stride + lane
               for p in range(planes) for lane in range(0, size, 16)]
    return 73 + index, width, height, size, offsets


def padding(i):
    slot, width, height, size, offsets = layout(i)
    stores = '\n    '.join(f'scratch[(offset + {base}u) / 16u] = uint4(0);' for base in offsets)
    params = dict(ID=i, SLOT=slot, MAX_X=width - 1, MAX_Y=height - 1, ROW=width * size,
                  SIZE=size, BASE=offsets[0], STORES=stores)
    template = Path(__file__).with_name('padding.metal').read_text()
    return re.sub(r'@(\w+)@', lambda m: str(params[m[1]]), template)


def verify(dest=ROOT):
    hashes = {i: digest(padding(i).encode()) for i in PSOS}
    for i, sha in hashes.items():
        checked(dest / 'loops' / f'{i}.metal', sha)
    return hashes


def generate(dest: Path):
    raw_shaders()
    (dest / 'loops').mkdir(parents=True, exist_ok=True)
    for i in PSOS:
        (dest / 'loops' / f'{i}.metal').write_text(padding(i))
    return verify(dest)


if __name__ == '__main__':
    generate(ROOT)
    print(f'Verified {len(PSOS)} padding shaders and generated Metal kernels')
