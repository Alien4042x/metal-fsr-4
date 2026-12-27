"""Opt-in GPU comparison for the SDK 2.4.0 hidden Cube. Never stage into a game."""
import argparse
from contextlib import contextmanager
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode=True
import gpu_replay as gp
import compare_sdk
from gpu_replay import OUT, PROJECT, app, kcd, need, sustain
import matrix
import post
from tile_color import cache_colors
sys.path.insert(0,str(gp.TAIL))
import residual

ROOT=OUT/'gpu'
PAIR=ROOT/'upscaler'
cube=gp.camera.fixture.cube


def build():
    need(not ROOT.exists(),'preserve existing trial')
    with tempfile.TemporaryDirectory(dir=OUT,prefix='gpu-build-') as tmp:
        dst=Path(tmp)/'trial'
        pair=dst/'upscaler'
        pair.mkdir(parents=True)
        (dst/'cube').mkdir()
        transform=post.transform
        with patch.object(post,'transform',lambda src,key:cache_colors(transform(src,key))):
            matrix.generate(kcd.BASE/'direct',dst/'matrix',matrix.STAGES)
        changed={p.name for p in (dst/'matrix').iterdir()
                 if p.read_bytes()!=(kcd.BASE/'matrix'/p.name).read_bytes()}
        need(changed=={'428fcc358760a46a.metal','d8a918e7384f9cbf.metal','graph.json'},'post shader drift')
        rcas=dst/'cube/rcas.metal'
        shutil.copyfile(kcd.BASE/'cube/rcas.metal',rcas)
        shutil.copyfile(gp.PAIR/app.probe.LOADER,pair/app.probe.LOADER)
        graph=app.sha(dst/'matrix/graph.json')
        subprocess.run(['xcrun','clang++','-std=c++17','-arch','arm64','-O3','-fobjc-arc',
            '-fvisibility=hidden','-dynamiclib','-Wall','-Wextra','-Werror','-DWF_FSR412_CUBE',
            '-DWF_FSR412_KCD',f'-DCUBE_GRAPH_SHA="{graph}"',f'-DCUBE_RCAS_SHA="{app.sha(rcas)}"',
            PROJECT/'src/runtime/fsr4_full_metal_register_final.mm','-framework','Foundation',
            '-framework','Metal','-o',pair/'native.dylib'],check=True)
        # Prime the twelve new pipelines before recording any timings.
        lib,hashes=cube.stage(Path(tmp),('conv','round','late'))
        rewrite(lib.parent,hashes)
        archive=lib.with_name('game-fast-v1.metalarc')
        shutil.copyfile(kcd.ARC,archive)
        shutil.copyfile(OUT/'pinned.dylib',lib)
        invoke=gp.bridge(lib)
        invoke(0)
        invoke(2)
        archive.rename(dst/'warm.metalarc')
        dst.rename(ROOT)
        print('Trial graph',graph)


def rewrite(tail,hashes):
    before=hashes('fast')
    expected={f'compact/{p}.metal' for p in residual.PASSES}
    for p in residual.PASSES:
        path=tail/'compact'/f'{p}.metal'
        source=path.read_text()
        shape=residual.layout(p)
        old='\n'.join(residual.body(shape,True))+'\n'
        need(source.endswith(old),'unexpected residual shader '+str(p))
        path.write_text(source[:-len(old)]+'\n'.join(residual.body(shape,True,reuse=True))+'\n')
    after=hashes('fast')
    need(before.keys()==after.keys() and {k for k in before if before[k]!=after[k]}==expected,
         'expected twelve changed residual passes')


@contextmanager
def trial(tuned):
    if not tuned:
        yield gp.PAIR
        return
    stage=cube.stage
    def private_stage(*args):
        lib,hashes=stage(*args)
        rewrite(lib.parent,hashes)
        return lib,hashes
    need(app.sha(PAIR/app.probe.LOADER)==app.sha(gp.PAIR/app.probe.LOADER) and
         app.sha(ROOT/'cube/rcas.metal')==app.sha(kcd.BASE/'cube/rcas.metal'),'trial input drift')
    with patch.object(kcd,'BASE',ROOT),patch.object(kcd,'ARC',ROOT/'warm.metalarc'), \
            patch.object(sustain,'PAIR',PAIR),patch.object(compare_sdk,'PAIR',PAIR), \
            patch.object(cube,'stage',private_stage):
        yield PAIR


def compare_fg():
    """Compare the two staged libraries against the same captured GPU data."""
    with tempfile.TemporaryDirectory(dir=gp.WORK,prefix='replay-') as tmp:
        libs=[]
        for tuned in (False,True):
            folder=Path(tmp)/str(int(tuned))
            folder.mkdir()
            with trial(tuned):
                lib,_=cube.stage(folder,('conv','round','late'))
                shutil.copyfile(OUT/'pinned.dylib',lib)
                shutil.copyfile(kcd.ARC,lib.with_name('game-fast-v1.metalarc'))
                libs.append(lib)
        return gp.replay(libs,60)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--tuned',action='store_true')
    cli.add_argument('--capture',action='store_true')
    cli.add_argument('--dry-run',action='store_true')
    cli.add_argument('--blocks',type=int,choices=range(2,33,2),default=6)
    args=cli.parse_args()
    if args.name=='build':
        build()
    elif args.name=='replay':
        import json
        times=compare_fg()
        (gp.WORK/'replay.json').write_text(json.dumps(times)+'\n')
    else:
        with trial(args.tuned) as pair:
            if args.capture:
                gp.capture(args.name,args.dry_run,snapshot=False,pair=pair)
            else:
                sustain.run(argparse.Namespace(**vars(args),verify=False,handoff='park',no_apple_hud=False))
