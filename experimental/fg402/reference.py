"""One-shot Cube image control with all 191 generation passes on D3D12."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode=True
from compare_sdk import app, camera, kcd, smoke, need, OUT, PROJECT, PAIR, route, verify_provider
sys.path.insert(0,str(app.probe.HERE/'game'))
import triplet

COUNT=8


def check(folder, fast):
    trace=(folder/'dxgi.log').read_text()
    log=(folder/'game.log').read_text(errors='replace')
    need(' ERROR ' not in trace and 'FG_GAME_FALLBACK' not in log and 'FG402 unexpected' not in log
         and 'FG402_VERIFIED id=f600000001000002 name=4.0.2' in log
         and 'shader replacement 78/78 hr=00000000' in log and 'CUBE_PINNED' not in log
         and f'PASS direct_ffx_cube frames={COUNT} captures=0' in log,'reference provider or graph')
    need(re.findall(r' REFERENCE frame=(\d+) metal=0 dx12=191',trace)==[str(i) for i in range(COUNT)]
         and ' ASYNC_DONE ' not in trace and 'CAMERA_MISS' not in trace, 'incomplete D3D12 graph')
    with patch.object(camera,'COUNT',COUNT):
        camera.check_samples(log,trace)
    rows=smoke.rows(folder/'cadence.csv',COUNT)
    need(all(row['mode']=='amd402' and int(row['generated'])==i+1 and int(row['game_ok'])==i+1
             and int(row['missing'])==0 and int(row['failures'])==0 for i,row in enumerate(rows)),
         'missing reference output')
    a,b=[triplet.verify(run/'triplet') for run in (folder,fast)]
    need(all(not t['all_black'] and not t['identical_rgb'] for t in (a,b)),'invalid triplet')
    meta=[t['metadata'] for t in (a,b)]
    need(all(x['format']==28 for x in meta)
         and all(meta[0][k]==meta[1][k] for k in ('previous_id','current_id','generated_id',
             'previous_sha256','current_sha256','clean_previous_sha256','clean_current_sha256')),
         'different reference input frames')
    import numpy as np
    images=[np.fromfile(run/'triplet/generated.raw',np.uint8).reshape(-1,4) for run in (folder,fast)]
    delta=np.abs(images[0][:,:3].astype('i2')-images[1][:,:3])
    result=dict(reference=a,fast=b,changed_rgb_pixels=int(np.count_nonzero(delta.any(axis=1))),
                max_rgb_delta=int(delta.max()),mean_rgb_delta=float(delta.mean()))
    (folder/'comparison.json').write_text(json.dumps(result,indent=2)+'\n')
    print({k:v for k,v in result.items() if not isinstance(v,dict)})


def run(name,fast,dry):
    with route(True),tempfile.TemporaryDirectory(dir=OUT,prefix='reference-') as tmp:
        dll=Path(tmp)/'reference.dll'
        cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
        subprocess.run([cxx,'-std=c++17','-O2','-Wall','-Wextra','-Werror','-shared','-static',
                        '-DUNICODE','-D_UNICODE','-DWF_FG_DIAGNOSTIC_CAPTURE','-DWF_FG401_GAME',
                        '-DWF_FG401_ASYNC','-DWF_FG402_CUBE','-DWF_FG401_VARIANT','-DWF_FG402_REFERENCE',
                        '-I.local/fg402','-I.local/fg402/sdk','src/dxgi/proxy.cpp','src/dxgi/exports.def',
                        '-o',dll,'-ld3d12','-ldxgi','-ldxguid','-ld3dcompiler','-lbcrypt'],cwd=PROJECT,check=True)
        prepare=smoke.prepare
        def stage(*args):
            fx,prefix,env=prepare(*args)
            env.update(camera.SETTINGS)
            with (fx/'scene_ffx_gamepath.hlsl').open('a') as f:
                f.write('\nfloat2 MotionOnlyPS(VsOut input) : SV_Target0 {return input.motion;}\n')
            return fx,prefix,env
        folder=Path(tmp)/'dry' if dry else app.run_dir(name,'smoke-runs')
        if dry:folder.mkdir()
        with patch.object(kcd,'TARGET',PAIR),patch.object(smoke,'QUALITY_PROFILES',(smoke.KCD_PROFILES[0],)), \
                patch.object(smoke,'prepare',stage), kcd.lite_fixture(COUNT,camera.scene):
            camera.fixture.launch(folder,dll,kcd.PIN,dry,False,True,kcd.ARC)
        if not dry:
            verify_provider(folder,True,reference=True)
            check(folder,app.run_dir(fast,'smoke-runs'))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('fast')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    run(args.name,args.fast,args.dry_run)
