"""Replay captured control and fast scratch inputs against the tuned Cube library."""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
import sys
import subprocess
import tempfile
from unittest.mock import patch
import numpy as np

import cube
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tail'))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import replay_stages as replay
from probe import need

PIN = '04178991d554e1dc14a59e0e973d01bdad800e36add847069a23d7e14506c2bd'
CAPTURES = ('cube-3440-ghp1vl3j','cube-3440-x7yla3ag')
FILES = ('early-before','early-after','u0-before','u0-after','t0')


def extract(folder):
    source=cube.SOURCE / 'fast-evidence.tar.zst'
    need(cube.app.sha(source)==PIN,'unknown reference')
    names={f'{name}/{file}.bin' for name in CAPTURES for file in FILES}
    names.update(f'{name}/verified.json' for name in CAPTURES)
    names.update('cube-3440-xv7xis7w/'+file+'.bin' for file in ('early-before','early-after','u0-before'))
    # The fingerprint above pins all members. Stream only the two required
    # captures from the large zstd archive using the system libarchive.
    subprocess.run(['/usr/bin/tar','-xf',source,'-C',folder,*sorted(names)],check=True)
    need(all((folder/name).is_file() and not (folder/name).is_symlink() for name in names),'bad capture')
    need(cube.app.sha(source)==PIN,'reference changed while reading')
    for foldername in CAPTURES:
        directory=folder/foldername
        meta=json.loads((directory/'verified.json').read_text())
        need(meta['scratch_sha256']['t0']==replay.PINS['t0'],'unexpected weights')
        for file in FILES:
            path=directory/(file+'.bin')
            need(path.stat().st_size==(10657152 if file=='t0' else replay.run.SCRATCH),'wrong length')
            with path.open('rb') as f:
                need(hashlib.file_digest(f,'sha256').hexdigest()==meta['scratch_sha256'][file],'bad reference')
    return tuple(folder/n for n in CAPTURES)


def check(pinned,sizes,run):
    need(ctypes.sizeof(replay.StageArgs)==96 and cube.app.sha(sizes)==replay.PINS['b1'],'unexpected ABI or dimensions')
    need(b'CUBE_PINNED zero_weights=' in pinned.read_bytes(),'missing padding verification')
    with tempfile.TemporaryDirectory(dir=cube.probe.OUT,prefix='check-perf-') as tmp:
        root=Path(tmp)
        a,b=extract(root)
        lib,hashes=cube.stage(root, ['conv','round','late'])
        shutil.copyfile(pinned,lib.parent/'tail.dylib')
        stages=[(2,147,'early',28<<20),(154,35,'u0',64<<20)]
        weights=np.fromfile(a/'t0.bin',np.uint8)
        constants=np.tile(np.fromfile(sizes,np.uint8),147)
        rec=dict(tail='fast',tail_sha256=hashes('fast'))
        data=(rec,{},stages,weights,constants)
        if run:
            with patch.object(replay.probe,'OUT',root),patch.object(replay.probe,'tail_hashes',hashes):
                result=replay.execute(a,b,data)
            result.update(archive=PIN,library=cube.app.sha(pinned),
                          changed={k:v for k,v in rec['tail_sha256'].items() if Path(k).stem in ('154','176','188')})
            return result
        return {'inputs_verified':True}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('pinned', type=Path)
    cli.add_argument('sizes',type=Path)
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    if args.output:
        need(not args.output.exists(),'use a new output file')
    result=check(args.pinned,args.sizes,bool(args.output))
    if args.output:
        with args.output.open('x') as out:
            json.dump(result,out,indent=2)
    print(json.dumps(result,indent=2))
