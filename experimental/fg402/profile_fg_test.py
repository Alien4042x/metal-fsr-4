#!/usr/bin/env python3
"""Check packed DXGI FG in a hidden KCD-style Cube without a game swapchain.

python3 experimental/fg402/profile_fg_test.py --candidate DIR --ntdll NTDLL

DIR contains the loader, standalone FG forwarder and DXGI candidates. Test 01
keeps the original upscaler, 11 selects ours. Both use a separate HUD list and
a moving camera. No proxy override or explicit FG backend is supplied.
Use --automatic-runtime DIR instead to exercise a complete, patched Wine
installation directly, with no AMD overrides, helper or original paths.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_cube as cube
from native_cube import BUILD, ROOT, SDK, need, win

sys.path.insert(0, str(ROOT / 'experimental/fg401/game/perf'))
import camera_fixture as fixture

EXE = 'renderer-test.exe'
COUNT = 8


def build(exe, standalone=False):
    need(not standalone, 'the packed DXGI fixture needs the SDK loader')
    scene = (ROOT / 'experimental/cube/scene.cpp').read_text()
    scene = fixture.scene(fixture.smoke.kcd_source(scene, (('performance', 1720, 720),)))
    # Keep the fresh-swapchain invariant. Require an actual version match
    # (SceneFFX verifies the selected ID), including in the original-only case.
    for old, new in [('!count&&s.fsr.ours,"expected fresh swapchain and Metal FSR"',
                      '!count&&s.fsr.selected&&s.fsr.label==(s.fsr.ours?wfFsr4VersionName:"3.1.5"),'
                      '"expected fresh swapchain and selected upscaler"'),
                     ('option("WF_CUBE_SECONDS",20,1,60)', 'option("WF_CUBE_SECONDS",20,1,120)')]:
        need(scene.count(old) == 1, 'profile fixture changed: ' + old)
        scene = scene.replace(old, new)
    cxx = os.environ.get('MINGW_CXX', str(Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-static', '-municode',
                    '-DWF_FSR_SDK_240', '-DWF_FG402_CUBE', '-DWF_FSR412_LITE', '-DWF_CUBE_CADENCE',
                    '-I', SDK, '-Isrc/runtime', '-Iexperimental/cube', '-x', 'c++', '-', '-o', exe,
                    # Model a renderer that statically imports the FidelityFX API.
                    '-x', 'none', '-Wl,-u,ffxQuery', SDK / 'signedbin/amd_fidelityfx_loader_dx12.lib',
                    '-ld3d12', '-ldxgi', '-ldxguid', '-ld3dcompiler', '-lpsapi'],
                   input=scene.encode(), cwd=ROOT, check=True)


def check(log, trace, frames, rows, case):
    need(log.count(f'PASS direct_ffx_cube frames={COUNT} ') == 1, 'incomplete Cube run')
    for marker in ('FAIL ', 'FG_GAME_FATAL', 'CAMERA_MISS', 'camera=static-test',
                   'FG_AUTO provider=', 'FG_NATIVE_DONE ', 'FG_PROVIDER_SWITCH', 'ASYNC_FALLBACK'):
        need(marker not in log and marker not in trace, 'unexpected marker: ' + marker)
    up = case == '11'
    version = '4.1.2' if up else '3.1.5'
    need('FG_DXGI_AUTO profile=packed' in log and 'FG_QUEUE_OBSERVER owner=dxgi mode=amd' in log,
         'missing automatic packed DXGI profile')
    need(('FG_QUEUE_OBSERVER bound=metal_fsr4' in log) == up, 'incorrect upscaler observer')
    need(len(frames) == COUNT, 'incomplete upscaler data')
    for i, frame in enumerate(frames):
        need([int(frame[k]) for k in ('frame', 'backend', 'fsr4_dispatches', 'original_dispatches')] ==
             [i, 4 if up else 3, (i + 1) * up, (i + 1) * (not up)], f'wrong upscaler at frame {i}')
    need(re.search(r' CONTEXT version=4\.0\.2 .* mode=fast ', trace) and
         'camera=live hudless=1' in trace, 'missing live camera or fast FG context')
    done = re.findall(r' DONE sequence=(\d+) frame=(\d+) metal=182 dx12=9 shared=1 ', trace)
    need(done == [(str(i + 1), str(i)) for i in range(5)], f'unexpected FG dispatch samples: {done}')
    admitted = re.findall(r' CAMERA frame=(\d+) render=1720x720 status=candidate prepared=1 '
                          r'layout=544 linked=[01] admitted=1 ', trace)
    need(admitted == list(map(str, range(COUNT))), 'incomplete camera admission')
    with patch.object(fixture, 'COUNT', COUNT):
        samples = fixture.check_samples(log, trace)
    need(samples == 5, 'incomplete FG camera sample')
    need(f'HUD_BOUNDARY_PROBE_STATS captured={COUNT} missing=0 generated={COUNT}' in log,
         'missing HUD boundary evidence')
    need(len(rows) == COUNT, 'incomplete cadence data')
    for i, row in enumerate(rows, 1):
        need(row['mode'] == 'amd402' and
             [row[k] for k in ('width', 'height', 'render_width', 'render_height')] ==
             ['3440', '1440', '1720', '720'], f'unexpected render configuration at frame {i}')
        need(all(int(row[k]) == i for k in ('game_ok', 'generated', 'captured', 'queue_copies')) and
             all(int(row[k]) == 0 for k in ('missing', 'other_status', 'failures')),
             f'expected one capture and one interpolation at frame {i}')
    return dict(case=case, upscaler=version, fg='4.0.2', route='packed', originals=len(rows),
                generated=int(rows[-1]['generated']), captured=int(rows[-1]['captured']),
                camera_samples=samples, fast_samples=len(done))


def run(root, cfg, cases, automatic=False):
    game, prefix = root / 'game', root / 'prefix'
    wine, server = (root / 'runtime/bin' / tool for tool in ('wine', 'wineserver'))
    shader = game / 'scene_ffx_gamepath.hlsl'
    need(shader.stat().st_nlink == 1 and not shader.is_symlink() and shader.resolve().is_relative_to(root),
         'expected private Cube shader')
    with shader.open('a') as f:
        f.write('\nfloat2 MotionOnlyPS(VsOut input) : SV_Target0 {return input.motion;}\n')
    need(not prefix.exists() and not prefix.is_symlink(), 'expected an unused prefix')
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'LOGNAME', 'LANG', 'TMPDIR', 'PATH') if k in os.environ}
    env.update(WINEPREFIX=str(prefix), WINEUSYNC='1', WINE_X64_TRANSLATOR='apple', WINEDEBUG='-all,err+all',
               GRAPHICS_BACKEND='d3dmetal', D3DMETAL_RUNTIME_DIR=cfg['d3dmetal'],
               CROSSARCH_RUNTIME_DIR=cfg['d3dmetal'],
               WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=')
    try:
        for command in (('wineboot.exe', '-i'), ('reg.exe', 'add', rf'HKCU\Software\Wine\AppDefaults\{EXE}',
                                                   '/v', 'Version', '/d', 'win11', '/f')):
            setup = subprocess.run([wine, *command], cwd=game, env=env, timeout=60,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            need(setup.returncode == 0, f'{command[0]} failed ({setup.returncode}): '
                 + setup.stdout[-1200:].decode(errors='replace'))
        # A standalone forwarder is installed for bare imports. DXGI must still
        # load the packed SDK DLL by its absolute path, without routing it twice.
        bundled = win(root / 'runtime/lib/wine/fg-4.0.2' / cube.FG).removesuffix('.dll')
        overrides = (env['WINEDLLOVERRIDES'] + ';amd_fidelityfx_loader_dx12=b;amd_fidelityfx_upscaler_dx12=n'
                     + ';' + bundled + '=n;amd_fidelityfx_framegeneration_dx12=b,n')
        for case in cases:
            output = root / case
            output.mkdir()
            options = dict(env, Enabled_Metal_FSR4=case[0], Enabled_Metal_FG=case[1],
                           WF_CUBE_PROVIDER='fsr4' if case[0] == '1' else 'original31',
                           WF_CUBE_HUDLESS_TEST='1', WF_CUBE_EXTERNAL_FG='1', WF_CUBE_PROFILE_PROBE='1',
                           WF_CUBE_HUD_BOUNDARY_PROBE='separate-list', WF_CUBE_VISIBLE='0',
                           WF_CUBE_WIDTH='3440', WF_CUBE_HEIGHT='1440', WF_CUBE_RENDER_WIDTH='1720',
                           WF_CUBE_RENDER_HEIGHT='720', WF_CUBE_SECONDS='120', WF_CUBE_FRAMES=str(COUNT),
                           CADENCE_SAMPLES=str(COUNT), FSR_LAB_OUTPUT_DIR=win(output),
                           METAL_FG_TRACE_PATH=win(output / 'dxgi.log'), METAL_FG_PRESENT_LOG=win(output / 'cadence.csv'),
                           METAL_FG401_WAIT_READY='1', METAL_FG_CACHE_DIR=str(root / 'metal-cache'))
            if not automatic:
                options.update(WINEDLLPATH=str(root / 'package'), WINEDLLOVERRIDES=overrides,
                               METAL_FSR4_ORIGINAL_LOADER=win(game / 'original-loader.dll'),
                               METAL_FSR4_LIBRARY='\\??\\' + win(ROOT / 'release/lib/metal-fsr4.dylib'))
            logfile, diagnostics, trace = output / 'game.log', output / 'diagnostics.log', output / 'dxgi.log'
            try:
                # Keep the Cube camera oracle separate from concurrent SDK diagnostics.
                with logfile.open('xb') as log, diagnostics.open('xb') as errors:
                    result = subprocess.run([wine, game / EXE], cwd=game, env=options, stdin=subprocess.DEVNULL,
                                            stdout=log, stderr=errors, timeout=145)
                need(result.returncode == 0, f'Cube {case} exited with {result.returncode}')
                text = logfile.read_text(errors='replace') + '\n' + diagnostics.read_text(errors='replace')
                with (output / 'frames.csv').open() as frames, (output / 'cadence.csv').open() as cadence:
                    report = check(text, trace.read_text(), list(csv.DictReader(frames)),
                                   list(csv.DictReader(cadence)), case)
                print(json.dumps(report), flush=True)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                for path in (logfile, diagnostics, trace):
                    if path.is_file():
                        print(path.name, path.read_text(errors='replace')[-1600:], flush=True)
                raise
    finally:
        if prefix.is_dir() and not prefix.is_symlink() and prefix.resolve().parent == root:
            for opt in ('-k', '-w'):
                subprocess.run([server, opt], env=env, check=opt == '-w', timeout=30)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group()
    source.add_argument('--candidate', type=Path, help='Directory with the three candidate DLLs')
    source.add_argument('--automatic-runtime', type=Path, help='Wine root with both patches and merged lib/')
    cli.add_argument('--ntdll', type=Path, help='Private Wine loader, defaults to DIR/ntdll.dll')
    cli.add_argument('--case', action='append', choices=('01', '11'))
    cli.add_argument('--build-only', action='store_true')
    # cube.stage also handles standalone SDK tests with their own runtime.
    cli.set_defaults(standalone_316=None, runtime=None)
    args = cli.parse_args()
    args.case = args.case or ['01', '11']
    need(len(set(args.case)) == len(args.case), 'duplicate case')
    need(args.build_only or args.candidate or args.automatic_runtime, 'provide --candidate or --automatic-runtime')
    need(not args.automatic_runtime or not args.ntdll, 'use the runtime’s own ntdll for automatic mode')
    args.direct = args.candidate / cube.FG if args.candidate else None
    args.omit_metal = False
    config = {} if args.build_only else json.loads((ROOT / '.local/fg401/inputs.json').read_text())
    with tempfile.TemporaryDirectory(dir=None if args.build_only else BUILD, prefix='profile-fg-') as name:
        work = Path(name).resolve()
        if args.automatic_runtime and not args.build_only:
            game = work / 'game'
            game.mkdir()
            build(game / EXE)
            subprocess.run(['/bin/cp', '-cR', args.automatic_runtime.resolve(strict=True), work / 'runtime'], check=True)
            if (work / 'runtime/lib/d3dmetal').is_dir():
                config['d3dmetal'] = str(work / 'runtime/lib/d3dmetal')
            for name in ('scene_ffx_gamepath.hlsl', 'amd_fidelityfx_upscaler_dx12.dll', 'dxcompiler.dll', 'dxil.dll'):
                shutil.copyfile(Path(config['scene']) / name, game / name)
            for name in (cube.LOADER, cube.FG):
                shutil.copyfile(SDK / 'signedbin' / name, game / name)
        else:
            with patch.object(cube, 'EXE', EXE), patch.object(cube, 'build', build):
                cube.stage(work, args, config)
        if not args.build_only:
            run(work, config, args.case, automatic=bool(args.automatic_runtime))
