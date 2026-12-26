"""Generate and validate the nine pinned shader inputs. All generated files stay local."""
import argparse
import hashlib
from pathlib import Path
import re
import sys
import even

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract_dxil import dxbc_at
from probe import SDK, FG, HERE, SPECS, OUT, checked, need

ROOT = OUT / 'native_range'
PSOS = range(168, 177)
SPECS_BY_ID = {s['id']: s for s in SPECS['shaders']}
# The four ordinary DXIL passes are present in the full 194-shader manifest.
PADDING = {
    169: (80, 8555136, '95c7bbedb0b0ad388e5af93959e144602e604a31169b32d812a043a2321554ab'),
    171: (81, 6292992, 'a537c07c62522c15552e07fad11250134764ccabc9cb6f21bf7e3deb2d559023'),
    173: (82, 8555136, '5493e4bdf863abe5764f7a41373bb2838c4b386ab70f694876d5be1c4d52add5'),
    175: (83, 6292992, '9d698cf3ce295d8d2116a9bf9ac89d6c414ad8602760732edd4f0c8e84db4648'),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def padding(i):
    slot, base, _ = PADDING[i]
    template = Path(__file__).with_name('padding.metal').read_text()
    return template.replace('@ID@', str(i)).replace('@SLOT@', str(slot)).replace('@BASE@', str(base))


def raw_shaders():
    rows = re.findall(r'\{(\d+), "(\w{64})", (?:".*?"|nullptr)\}',
                      (HERE / 'fg_shader_cache_manifest.hpp').read_text())
    need(len(rows) == 194 and all(rows[i] == ('3960', p[2]) for i,p in PADDING.items()),
         'unexpected padding manifest')
    provider = checked(SDK / FG, SPECS['provider_sha256']).read_bytes()
    ids = {v[2]: i for i,v in PADDING.items()}
    result = {}
    for hit in re.finditer(b'DXBC', provider):
        blob = dxbc_at(provider, hit.start())
        if blob and len(blob) == 3960:
            i = ids.get(digest(blob))
            if i is not None:
                need(i not in result, 'duplicate padding shader')
                result[i] = blob
    need(result.keys() == PADDING.keys(), 'incomplete padding set')
    return result


def verify(dest=ROOT):
    hashes = {}
    for i in PSOS:
        dx = PADDING[i][2] if i % 2 else SPECS_BY_ID[i]['lowered_sha256']
        checked(dest / 'dxil' / f'{i}.bin', dx)
        hashes[i] = {'dxil': dx}
        for j, name in enumerate(('base','loops'), 1):
            metal = digest(padding(i).encode()) if i % 2 else even.PINS[i][j]
            checked(dest / name / f'{i}.metal', metal)
            hashes[i][name] = metal
    return hashes


def prepare(reference, dest=ROOT):
    even.generate(reference / 'work', dest)
    raw = raw_shaders()
    (dest / 'dxil').mkdir(exist_ok=True)
    for i in PSOS:
        if i % 2:
            blob = raw[i]
            for name in ('base', 'loops'):
                (dest / name / f'{i}.metal').write_text(padding(i))
        else:
            row = SPECS_BY_ID[i]
            blob = checked(reference / 'fg401-shaders' / row['lowered_file'], row['lowered_sha256']).read_bytes()
        (dest / 'dxil' / f'{i}.bin').write_bytes(blob)
    verify(dest)


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('reference', type=Path)
    prepare(args.parse_args().reference)
    print('Verified 9 DXIL shaders, 5 Metal pairs and 4 padding kernels')
