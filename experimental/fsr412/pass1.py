"""M4 Pro pass 1 for the fixed 3440 x 1440 Lite graph. No extra buffers."""
from hashlib import sha256
from pathlib import Path
import re
import struct


PINS = {
    'e27c8dafe154be54': 'db3c86c8d05dc7b15fa6a8363acc13ffb568c8c19e2068204ebd5c3ebb5413af',
    '2e6ddc7839a6677e': '535782faf38f276ba970d8006643bd7bc11dcff697c29eb49809754f24e68d9c',
}


def _weights(source):
    """Return signed bytes in [tap][output][input] order for each embedded filter."""
    data = bytearray()
    spatial, = re.findall(r'constant spvUnsafeArray<uint, 576> .*?\(\{ (.*?) \}\);', source)
    data.extend(struct.pack('<576I', *map(int, re.findall(r'(\d+)u', spatial))))
    # Each inline dot is nested right to left, starting at the highest input word.
    for words, lines in ((4, 8), (8, 4)):
        rows = [re.findall(r'as_type<char4>\((\d+)u\)', line) for line in source.splitlines()
                if 'reduce_add(' in line and ('= max(int4(' if words == 4 else '= float4(int4(') in line]
        if len(rows) != lines or any(len(row) != 4 * words for row in rows):
            raise ValueError('pass1: unexpected embedded rows')
        for row in rows:
            for start in range(0, len(row), words):
                data.extend(struct.pack(f'<{words}I', *map(int, row[start:start + words][::-1])))
    return memoryview(data).cast('b')


def _pack(data):
    """Pretranspose to K x N. Place the two elements of each lane next to each other."""
    for base, taps, inputs, outputs in ((0, 9, 16, 16), (2304, 1, 16, 32), (2816, 1, 32, 16)):
        for tap in range(taps):
            for k in range(0, inputs, 8):
                for n in range(0, outputs, 8):
                    tile = []
                    for lane in range(32):
                        row = ((lane >> 1) & 3) + ((lane >> 4) * 4)
                        col = 2 * (lane & 1) + 4 * ((lane >> 3) & 1)
                        i = base + (tap * outputs + n + col) * inputs + k + row
                        tile.append(f'half2({data[i]},{data[i + inputs]})')
                    yield ','.join(tile)


def transform(source: str, key: str) -> str:
    if key not in PINS or sha256(source.encode()).hexdigest() != PINS[key]:
        raise ValueError('pass1: unknown direct shader ' + key)
    shifts = re.findall(r'>> int4\((\d+)\);', source)
    scales, = re.findall(r'float _\d+ = _\d+ \? ([.\d]+) : [.\d]+;', source)
    if len(shifts) != 9 or len(set(shifts[1:])) != 1:
        raise ValueError('pass1: unknown requantization')
    packed = ',\n'.join(_pack(_weights(source)))
    template = Path(__file__).with_suffix('.metal').read_text()
    return (template.replace('@WEIGHTS@', packed)
            .replace('@SPATIAL@', str(2.0 ** -int(shifts[0])))
            .replace('@EXPAND@', str(2.0 ** -int(shifts[1])))
            .replace('@DOWN@', scales))
