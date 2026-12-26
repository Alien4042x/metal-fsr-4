"""Specialize the 24-channel input of Fast PSO 154 on the pinned model."""
from hashlib import sha256
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[4] / '.local/fg401/tail/tiles/154.metal'
PIN = '4e43f474709ac33f16280d00d52130a6f994a423fc3d9b1c7e7483df5a190d5c'


def convert(src):
    if sha256(src.encode()).hexdigest() != PIN:
        raise ValueError('unexpected fast pass 154')
    # 3x3 taps. Each tap visits both 16-pixel tiles for each output plane.
    # In the second K block the convolution has 8 real columns, 8 zero
    # columns. The profiled library checks these zeros before any dispatch.
    loop='for (uint k=0; k<16; k+=8) {'
    head,*parts=src.split(loop)
    if len(parts)!=72:
        raise ValueError('loop count')
    result=[head]
    for i,part in enumerate(parts):
        pos,block=divmod(i,8)
        bank=block//4
        upper=(block//2)%2
        weight=re.search(r'simdgroup_load\(a0, .*?initializer\) \+ \((v\d+) >> 1\)',part)[1]
        base=re.search(rf'{weight} = (v\d+) \+ 10354560u;', src)[1]
        stride='v667' if bank else 'v272'
        if f'{base} = 9216u * {stride} + {512*pos+4608*upper}u;' not in src:
            raise ValueError('unexpected convolution weight address')
        result.extend([loop.replace('k<16','k<8') if upper else loop,part])
    return ''.join(result)


def generate(folder):
    if folder.resolve()==SOURCE.parent.resolve():
        raise ValueError('use a separate output directory')
    (folder / SOURCE.name).write_text(convert(SOURCE.read_text()))
