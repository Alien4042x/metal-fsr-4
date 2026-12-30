"""Compare a fresh embedded upscaler with a saved Cube library and probe.mm report."""
import argparse
import json
from pathlib import Path
import tempfile

from build_cube import compile_native
from cube_check import check, MODES, W, H
from lite import digest, need


def verify(assets, report):
    reference=json.loads(report.read_bytes())
    matrix=assets/'matrix'
    graph=digest((matrix/'graph.json').read_bytes())
    need(reference['graph_sha256']==graph and reference['display']==[W,H] and
         reference['model']=='FSR4L-i8','mismatched probe reference')
    for mode,size in MODES.items():
        row=reference['variants'][mode]
        need(row['input']==list(size) and row['reset_bit_exact'] and
             len(row['reset_rgba16f_sha256'])==64,'bad reference for '+mode)
    with tempfile.TemporaryDirectory(prefix='lite-sharpen-') as name:
        binary=Path(name)/'upscale.dylib'
        compile_native(binary,graph,(assets/'cube/rcas.metal').read_bytes(),
                       kcd=True,packed_input=True,embed_matrix=matrix)
        original=check(MODES,assets/'native.dylib',assets=assets)
        current=check(MODES,binary,assets=None,unsharpened_reference=reference['variants'])
        for mode,hashes in original.items():
            need(current[mode][:5]==hashes,mode+' RCAS regression')
        return {mode:dict(sharpened_frames=len(original[mode]),toggle_frames=len(data)-7,
                          unsharpened_rgba16f=data[-3],packed_rgba16f=data[-1])
                for mode,data in current.items()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('assets',type=Path,help='saved directory with native.dylib, matrix/ and cube/')
    parser.add_argument('report',type=Path,help='probe.mm JSON from the same graph')
    args=parser.parse_args()
    print(json.dumps(verify(args.assets.resolve(),args.report)))
