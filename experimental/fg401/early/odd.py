"""Generate the eight 4K FG 4.0.1 padding kernels between PSOs 90 and 106."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need
from tail.odd import THREADS, digest

PSOS = range(91, 106, 2)
ROOT = OUT / 'early'
TEMPLATE = HERE / 'tail/padding.metal'
# SHA-256 of the eight concatenated hex digests in PSO order.
MANIFEST_PIN = '70de7d50332215dd67905cea6ebd296098462d191630676d3cce3687b6e62a63'
METAL_PIN = '1b47fce7cb5854c765f1d10a6cbb2bf114b75923bc4e7d1c6235192ec3f4f119'
BASES = (10971824, 7355696, 9202736, 7355696, 9202736, 7355696, 9202736, 7355696)


def raw_shaders():
    rows = re.findall(r'\{(\d+), "([a-f0-9]{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and digest(''.join(rows[i][1] for i in PSOS).encode()) == MANIFEST_PIN,
         'unexpected early padding manifest')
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
    need(result.keys() == set(PSOS), 'incomplete early padding set')
    return result


def layout(i):
    """Each plane contains 130 x 74 pixels, with two uint4 stores per pixel."""
    index = PSOS.index(i)
    width, height, size = 130, 74, 32
    offsets = [BASES[index] + p * width * height * size + lane
               for p in range(6) for lane in (0, 16)]
    return 43 + index, width, height, size, offsets


def padding(i):
    slot, width, height, size, offsets = layout(i)
    stores = '\n    '.join(f'scratch[(offset + {base}u) / 16u] = uint4(0);' for base in offsets)
    params = dict(ID=i, SLOT=slot, MAX_X=width - 1, MAX_Y=height - 1, ROW=width * size,
                  SIZE=size, BASE=offsets[0], STORES=stores)
    return re.sub(r'@(\w+)@', lambda m: str(params[m[1]]), TEMPLATE.read_text())


def programs():
    sources = {i: padding(i).encode() for i in PSOS}
    hashes = {i: digest(code) for i, code in sources.items()}
    need(digest(''.join(hashes.values()).encode()) == METAL_PIN, 'unexpected early padding code')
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
    print(f'Verified {len(PSOS)} early padding shaders and generated Metal kernels')
