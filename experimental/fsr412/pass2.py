"""Specialize the two SPIRV-Cross translations of the 2160 Lite residual block."""
import hashlib
from pathlib import Path
import re
import struct
from winograd import specialize, transform_weights


# The layout and quantizers below apply only to these exact direct translations.
_DIRECT = {
    'd0c684ffca8c6585': '22b38c094c59e72288a2bb441bdcdfb782bc33003a33f37341a1a9074c0aa7e5',
    'efa330e2a343e1ab': 'f698b50bf5253836f270d43238f7cb679b729f91274044bcfbceb7a24e5f8825',
}


def _weights(source, symbol, name, taps, inputs, outputs, *, winograd=False):
    """Transpose the int8 kernels into 8x8 input-by-output tiles in lane order."""
    count = taps * inputs * outputs
    pattern = rf'constant spvUnsafeArray<uint, {count//4}> {symbol} = .*?\(\{{ (.*?) \}}\);'
    (values,) = re.findall(pattern, source)
    words = [int(x.removesuffix('u')) for x in values.split(', ')]
    raw = struct.unpack(f'<{count}b', struct.pack(f'<{count//4}I', *words))
    if winograd:
        raw, _ = transform_weights(raw)
        taps, count = 16, len(raw)
    rows = []
    for tap in range(taps):
        for i in range(0, inputs, 8):
            for o in range(0, outputs, 8):
                tile = []
                for lane in range(32):
                    # The same fragment coordinates as pass2.metal.
                    k = i + ((lane >> 2) & 4) + ((lane >> 1) & 3)
                    n = o + ((lane >> 1) & 4) + ((lane & 1) << 1)
                    pos = (tap * outputs + n) * inputs + k
                    tile.append(f'half2({raw[pos]},{raw[pos+inputs]})')
                rows.append(','.join(tile))
    return f'constant half2 {name}[{count//2}] = {{\n' + ',\n'.join(rows) + '\n};'


def transform(source: str, key: str, *, winograd=False) -> str:
    if hashlib.sha256(source.encode()).hexdigest() != _DIRECT.get(key):
        raise ValueError(f'Unexpected direct pass2 shader {key}')
    tables = [
        _weights(source, '_1706', 'spatialW', 9, 16, 16, winograd=winograd),
        _weights(source, '_1707', 'expandW', 1, 32, 64),
        _weights(source, '_1708', 'projectW', 1, 64, 32),
    ]
    template = Path(__file__).with_suffix('.metal').read_text()
    return specialize(template, winograd).replace('// WEIGHTS', '\n'.join(tables))
