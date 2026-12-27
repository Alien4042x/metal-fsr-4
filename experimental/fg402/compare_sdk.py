"""Strict, isolated Cube comparison. Never switch a game's active provider."""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import shutil
from unittest.mock import patch

sys.dont_write_bytecode=True
from versions import OUT, FG, app, inputs, PROJECT
import shaders
sys.path.insert(0,str(app.probe.HERE/'game/perf'))
import camera_fixture as camera

smoke,kcd,need=camera.smoke,camera.kcd,app.need
PAIR=OUT/'upscaler'
BASE_NATIVE=kcd.CHECK/'response-transfer/native.dylib'
ARTIFACTS=('variant_manifest.hpp','control.dll','dxgi.dll','pinned.dylib','build.json',
           'upscaler/'+app.probe.LOADER,'upscaler/native.dylib')
CACHE=OUT/'fg401-shaders'


def prepare():
    import build_cube
    inputs()
    with tempfile.TemporaryDirectory(dir=OUT,prefix='loader-') as tmp:
        loader=build_cube.build_loader(Path(tmp),sdk240=OUT/'sdk')
        need(b'LOADER_SDK upscaler_headers=' in loader.read_bytes(), 'wrong loader headers')
        PAIR.mkdir(exist_ok=True)
        loader.replace(PAIR/loader.name)
        shutil.copyfile(BASE_NATIVE,PAIR/'native.dylib')
    rows,new=shaders.compare()
    build=json.loads((OUT/'build.json').read_text())
    need(build['provider']==app.sha(OUT/FG),'different shader source')
    hashes=build['hashes']
    need(set(hashes)=={r['sha256'] for r in rows if r['matrix']}, 'wrong translated set')
    for key,h in hashes.items():
        app.probe.checked(CACHE/(key+'.bin'),h)
    # Passes 0..190 are checked at each dispatch. Preparation PSOs follow
    # these in the lookup table and are always executed as supplied by AMD.
    old=shaders.containers(app.FG)
    prior=re.findall(r'\{\d+, "([a-f0-9]+)",',(app.probe.HERE/'fg_shader_cache_manifest.hpp').read_text())
    prep={old[k][0][b'PSV0'] for k in prior[191:]}
    extra=[k for k,(c,_) in new.items() if c.get(b'PSV0') in prep]
    # The SDK also creates a pipeline for its optional WatermarkCB pass.
    overlay='fc6ed0dd15361611c4cf8f0673f9e48733c13de409cc43099b9d435deae4213d'
    need(b'WatermarkCB' in shaders.ir(new[overlay][0]),'unexpected overlay shader')
    keys=[row['sha256'] for row in rows]+extra+[overlay]
    need(len(keys)==len(set(keys)) and len(extra)==5,'unexpected SDK entries')
    header=['static constexpr const char* providerSha256 = "'+build['provider']+'";',
            'static constexpr ShaderEntry shaderEntries[] = {']
    for k in keys:
        target='"'+hashes[k]+'"' if k in hashes else 'nullptr'
        header.append('    {%d, "%s", %s},'%(len(new[k][1]),k,target))
    (OUT/'variant_manifest.hpp').write_text('\n'.join(header+['};','']))
    subprocess.run(['xcrun','clang++','-fobjc-arc','-std=c++17','-O3','-Wall','-Wextra','-Werror',
                    '-arch','arm64','-framework','Foundation','-framework','Metal','-DTAIL_GAME_CACHE',
                    '-DTAIL_CUBE_PINNED','-DWF_FG402_CUBE','-dynamiclib','-o',OUT/'pinned.dylib',
                    'experimental/fg401/tail/metal.mm'],cwd=PROJECT,check=True)
    shell=['sh','experimental/fg401/game/build.sh']
    subprocess.run(shell+['.local/fg402/dxgi.dll'],cwd=PROJECT,check=True,
                   env=dict(os.environ,WF_FG401_ASYNC_BUILD='1',WF_FG402_CUBE='1'))
    subprocess.run(shell+['.local/fg402/control.dll'],cwd=PROJECT,check=True,
                   env=dict(os.environ,WF_FG401_ASYNC_BUILD='1',WF_FG402_CUBE='0'))
    (OUT/'binaries.json').write_text(json.dumps({f:app.sha(OUT/f) for f in ARTIFACTS},indent=2)+'\n')


@contextmanager
def route(current):
    need(camera.app is app,'different Cube launcher')
    inputs()
    cfg=app.common_inputs() if current else app.inputs()
    evidence=json.loads((OUT/'binaries.json').read_text())
    for name in ARTIFACTS:
        app.probe.checked(OUT/name,evidence[name])
    with ExitStack() as stack:
        stack.enter_context(patch.object(smoke,'WIN11_CUBE',True))
        stack.enter_context(patch.object(smoke,'SDK240',OUT/'sdk'))
        if current:
            stack.enter_context(patch.object(kcd,'PIN',OUT/'pinned.dylib'))
            cfg.update(driver=None,shaders=CACHE)
            build=json.loads((OUT/'build.json').read_text())
            for key,sha in build['hashes'].items():
                app.probe.checked(CACHE/(key+'.bin'),sha)
            def adapter(path,driver):
                need(driver is None,'no driver override for SDK ML')
                cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
                subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror','-O2','-static','-shared',
                                Path(__file__).with_name('adapter.cpp'),'-o',path,'-luuid'],check=True)
            stack.enter_context(patch.object(app,'build_adapter',adapter))
            stack.enter_context(patch.object(app,'inputs',lambda:dict(cfg)))
            stack.enter_context(patch.object(app,'FG',OUT/FG))
            stack.enter_context(patch.object(app.probe,'DRIVER',None))
            stack.enter_context(patch.object(smoke,'ML_VERSION','4.0.2'))
        yield OUT/('dxgi.dll' if current else 'control.dll')


def run(name,current,dry,stress,capture):
    with route(current) as dll:
        if stress:
            camera.stress_test(name,dll,PAIR,dry,3)
        else:
            camera.run(name,dll,PAIR,dry,diagnostics=capture)
        if dry:return
        folder=app.run_dir(name,'smoke-runs')
        verify_provider(folder,current)


def verify_provider(folder,current,reference=False):
    record=json.loads((folder/'check.json').read_text())
    log=(folder/'game.log').read_text(errors='replace')
    need(record['provider']==app.sha(app.FG) and record['driver']==app.probe.DRIVER
         and record['native']==app.sha(PAIR/'native.dylib') and record['loader']==app.sha(PAIR/app.probe.LOADER)
         and record['shaders']==78, 'mismatched staged inputs')
    verify_log(log,current,reference)


def verify_log(log,current,reference=False):
    common=('LOADER_SDK upscaler_headers=1001002','SCENE_SDK upscaler_headers=1001002',
            'model=FSR4L-i8 version=4.1.2 graph=', 'DLL_NATIVE_READY own_transport=1 scene_callback=0 model=4.1.2 lazy=1 verified=1',
            'shader replacement 78/78 hr=00000000','FG_PACING_SWAPCHAIN query=0 version=3.1.7')
    required=('FG402_TRANSLATION os=22000','FG402_MATRIX available=1 output=1','FG402_INTRINSIC enabled=1',
              'FG402_VERIFIED id=f600000001000002 name=4.0.2',) if current else (
              'FG401_VERIFIED id=f600000081000001 name=4.0.1',)
    if not reference:
        required+=('FG401_SHARED bytes=58397248 ' if current else 'FG401_SHARED bytes=232915648 ',)
    for token in common+required:
        need(token in log,'missing SDK evidence '+token)
    for token in ('unknown AMD shader','FG402 unexpected','FG_GAME_FALLBACK',
                  'FG401_VERIFIED' if current else 'FG402_VERIFIED'):
        need(token not in log,'unexpected SDK evidence '+token)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--control',action='store_true')
    cli.add_argument('--dry-run',action='store_true')
    kind=cli.add_mutually_exclusive_group()
    kind.add_argument('--stress',action='store_true')
    kind.add_argument('--capture',action='store_true')
    args=cli.parse_args()
    if args.name=='build':
        prepare()
    else:
        run(args.name,not args.control,args.dry_run,args.stress,args.capture)
