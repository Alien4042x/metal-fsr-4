#!/usr/bin/env python3
"""Check packed DXGI FG in a hidden KCD-style Cube without a game swapchain.

python3 experimental/fg402/profile_fg_test.py --candidate DIR --ntdll NTDLL
python3 experimental/fg402/profile_fg_test.py --candidate DIR --case 01 --size 1920x1080
python3 experimental/fg402/profile_fg_test.py --candidate DIR --case 11 --size 1920x1080 --dynamic-resolution
python3 experimental/fg402/profile_fg_test.py --candidate DIR --switch-presets --pixels /usr/bin/python3 --capture-phase 2

DIR contains the loader, standalone FG forwarder and DXGI candidates. Optional
metal-fg.dylib and metal-fsr4.dylib override the corresponding release copies.
The performance profile renders at half the selected output dimensions.
Use --switch-presets to change the upscaler on a single swapchain. Test 01
keeps the original upscaler, 11 selects ours. Both use a separate HUD list and
a moving camera. No proxy override or explicit FG backend is supplied.
Use --automatic-runtime DIR instead to exercise a complete, patched Wine
installation directly, with no AMD overrides, helper or original paths.
"""
import argparse
import csv
from functools import partial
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
import dynamic_resolution as drs
from native_cube import BUILD, ROOT, SDK, need, win

sys.path.insert(0, str(ROOT / 'experimental/fg401/game/perf'))
import camera_fixture as fixture

EXE = 'renderer-test.exe'
COUNT = 8


def profiles(dimensions, switch):
    w, h = (int(dimensions['WF_CUBE_' + axis]) for axis in ('WIDTH', 'HEIGHT'))
    first = ('performance', w // 2, h // 2)
    if not switch:
        return [first]
    return [first, ('ultraperf', w // 3, h // 3), ('quality', w * 2 // 3, h * 2 // 3),
            ('balanced', w * 10 // 17, h * 10 // 17), first]


def build(exe, standalone=False, *, dimensions, switch=False, dynamic=False, capture_phase=None):
    need(not standalone, 'the packed DXGI fixture needs the SDK loader')
    scene = (ROOT / 'experimental/cube/scene.cpp').read_text()
    # selectProfile() overwrites the environment's render dimensions at startup.
    scene = fixture.scene(fixture.smoke.kcd_source(scene, profiles(dimensions, switch)))
    if dynamic:
        need(not switch, 'DRS must keep the original upscaler context')
        scene = drs.scene(scene, dimensions)
    if switch:
        # A preset change recreates the upscaler and resets fsr.frames.
        # The camera and the swapchain keep a single continuous timeline.
        need(scene.count('bindCamera(fsr.frames)') == 2, 'camera fixture changed')
        scene = scene.replace('struct Scene {', 'struct Scene { unsigned cameraFrame=0;')
        scene = scene.replace('bindCamera(fsr.frames)', 'bindCamera(cameraFrame++)')
        if capture_phase is not None:
            scene = drs.delayed_capture(scene, capture_phase * COUNT)
    # Keep the fresh-swapchain invariant. Require an actual version match
    # (SceneFFX verifies the selected ID), including in the original-only case.
    for old, new in [('!count&&s.fsr.ours,"expected fresh swapchain and Metal FSR"',
                      '!count&&s.fsr.selected&&s.fsr.label==(s.fsr.ours?wfFsr4VersionName:"3.1.5"),'
                      '"expected fresh swapchain and selected upscaler"'),
                     ('option("WF_CUBE_WIDTH",128,32,3440)', f'option("WF_CUBE_WIDTH",128,32,{cube.MAX_SIZE[0]})'),
                     ('option("WF_CUBE_HEIGHT",96,24,1440)', f'option("WF_CUBE_HEIGHT",96,24,{cube.MAX_SIZE[1]})'),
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


def check(log, trace, frames, rows, case, dimensions, switch=False, dynamic=False):
    sequence = profiles(dimensions, switch)
    plan = drs.schedule(dimensions) if dynamic else [(w, h) for _, w, h in sequence for _ in range(COUNT)]
    total = len(plan)
    need(log.count(f'PASS direct_ffx_cube frames={total} ') == 1, 'incomplete Cube run')
    sizes = cube.check_sizes(log, dimensions)
    if dynamic:
        sizes.update(drs.check(log, trace, frames, plan))
    if switch:
        sizes['profiles'] = sequence
        sizes['frames_per_profile'] = COUNT
        need(trace.count(' CONTEXT version=4.0.2 ') == 1 and
             f' CAMERA_UPLOAD frames={total} misses=0 ' in trace, 'lost FG context or camera during switch')
        completed = re.findall(r'PROFILE_PROBE_END phase=(\d+) name=(\w+) frames=(\d+)', log)
        need(completed == [(str(i), name, str(COUNT)) for i, (name, _, _) in enumerate(sequence)],
             'incomplete preset sequence')
    for marker in ('FAIL ', 'FG_GAME_FATAL', 'CAMERA_MISS', 'camera=static-test',
                   'FG_AUTO provider=', 'FG_NATIVE_DONE ', 'FG_PROVIDER_SWITCH', 'ASYNC_FALLBACK'):
        need(marker not in log and marker not in trace, 'unexpected marker: ' + marker)
    up = case == '11'
    version = '4.1.2' if up else '3.1.5'
    need('FG_DXGI_AUTO profile=packed' in log and 'FG_QUEUE_OBSERVER owner=dxgi mode=amd' in log,
         'missing automatic packed DXGI profile')
    need(('FG_QUEUE_OBSERVER bound=metal_fsr4' in log) == up, 'incorrect upscaler observer')
    need(len(frames) == total, 'incomplete upscaler data')
    for i, frame in enumerate(frames):
        n = i % COUNT + 1 if switch else i + 1
        need([int(frame[k]) for k in ('frame', 'backend', 'fsr4_dispatches', 'original_dispatches')] ==
             [i, 4 if up else 3, n * up, n * (not up)], f'wrong upscaler at frame {i}')
    need(re.search(r' CONTEXT version=4\.0\.2 .* mode=fast ', trace) and
         'camera=live hudless=1' in trace, 'missing live camera or fast FG context')
    done = re.findall(r' DONE sequence=(\d+) frame=(\d+) metal=182 dx12=9 shared=1 ', trace)
    need(done == [(str(i + 1), str(i)) for i in range(5)], f'unexpected FG dispatch samples: {done}')
    admitted = re.findall(r' CAMERA frame=(\d+) render=(\d+x\d+) status=candidate prepared=1 '
                          r'layout=544 linked=[01] admitted=1 ', trace)
    # The probe logs only its first twelve admissions, then every 120th.
    expected = drs.admissions(plan) if dynamic else [(str(i), f'{w}x{h}') for i, (w, h) in enumerate(plan[:12])]
    need(admitted == expected, f'incomplete camera admission: {admitted}')
    with patch.object(fixture, 'COUNT', total):
        samples = fixture.check_samples(log, trace)
    need(samples == 5, 'incomplete FG camera sample')
    count = total - len(drs.ORIGINAL) if dynamic else total
    need(f'HUD_BOUNDARY_PROBE_STATS captured={count} missing=0 generated={count}' in log,
         'missing HUD boundary evidence')
    need(len(rows) == total, 'incomplete cadence data')
    generated = 0
    for i, row in enumerate(rows, 1):
        rw, rh = plan[i - 1]
        held = dynamic and i - 1 in drs.ORIGINAL
        generated += int(not held)
        expected = [dimensions['WF_CUBE_WIDTH'], dimensions['WF_CUBE_HEIGHT'], str(rw), str(rh)]
        need(row['mode'] == ('original401' if held else 'amd402') and
             [row[k] for k in ('width', 'height', 'render_width', 'render_height')] == expected,
             f'unexpected mode or render configuration at input {i - 1}: {row}')
        need(int(row['game_ok']) == i and
             all(int(row[k]) == generated for k in ('generated', 'captured', 'queue_copies')) and
             all(int(row[k]) == 0 for k in ('missing', 'other_status', 'failures')),
             f'expected {generated} captures and interpolations at input {i - 1}: {row}')
    return dict(case=case, upscaler=version, fg='4.0.2', route='packed', originals=len(rows),
                generated=int(rows[-1]['generated']), captured=int(rows[-1]['captured']),
                camera_samples=samples, fast_samples=len(done), **sizes)


def check_pixels(folder, dimensions, python):
    checker = ROOT / 'experimental/fg401/game/triplet.py'
    result = subprocess.run([python, '-B', checker, folder], stdout=subprocess.PIPE, check=True, timeout=60)
    stats = json.loads(result.stdout)
    meta = stats['metadata']
    need(all(meta[k] == int(dimensions['WF_CUBE_' + k.upper()]) for k in ('width', 'height')),
         'captured pixels have the wrong size')
    need(not stats['all_black'] and not stats['identical_rgb'], 'black or repeated RGB frame')
    return stats


def run(root, cfg, cases, dimensions, libraries, automatic=False, pixels=None, switch=False, dynamic=False,
        capture_phase=None):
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
                           **dimensions, WF_CUBE_SECONDS='120', WF_CUBE_FRAMES=str(COUNT),
                           CADENCE_SAMPLES=str(COUNT), FSR_LAB_OUTPUT_DIR=win(output),
                           METAL_FG_TRACE_PATH=win(output / 'dxgi.log'), METAL_FG_PRESENT_LOG=win(output / 'cadence.csv'),
                           METAL_FG401_WAIT_READY='1', METAL_FG_CACHE_DIR=str(root / 'metal-cache'))
            if dynamic:
                # The menu path skips the extra dormant upscaler in SceneFFX.
                options.update(WF_CUBE_MENU_AB='1', CADENCE_SAMPLES=str(len(drs.PERCENT)),
                               WF_CUBE_FRAMES=str(len(drs.PERCENT)))
            if not automatic:
                options.update(WINEDLLPATH=str(root / 'package'), WINEDLLOVERRIDES=overrides,
                               METAL_FSR4_ORIGINAL_LOADER=win(game / 'original-loader.dll'),
                               METAL_FSR4_LIBRARY='\\??\\' + win(root / 'runtime/lib/metal-fsr4.dylib'))
            logfile, diagnostics, trace = output / 'game.log', output / 'diagnostics.log', output / 'dxgi.log'
            if pixels:
                folder = output / 'triplet'
                folder.mkdir()
                if not dynamic and capture_phase is None:
                    (folder / 'capture.trigger').touch()
                options['METAL_FG401_TRIPLET_DIR'] = win(folder)
            try:
                # Keep the Cube camera oracle separate from concurrent SDK diagnostics.
                with logfile.open('xb') as log, diagnostics.open('xb') as errors:
                    result = subprocess.run([wine, game / EXE], cwd=game, env=options, stdin=subprocess.DEVNULL,
                                            stdout=log, stderr=errors, timeout=145)
                need(result.returncode == 0, f'Cube {case} exited with {result.returncode}')
                text = logfile.read_text(errors='replace') + '\n' + diagnostics.read_text(errors='replace')
                with (output / 'frames.csv').open() as frames, (output / 'cadence.csv').open() as cadence:
                    report = check(text, trace.read_text(), list(csv.DictReader(frames)),
                                   list(csv.DictReader(cadence)), case, dimensions, switch,
                                   **({'dynamic': True} if dynamic else {}))
                if libraries:
                    report['staged_libraries'] = libraries
                if pixels:
                    report['pixels'] = check_pixels(folder, dimensions, pixels)
                    if dynamic or capture_phase is not None:
                        arm = drs.ORIGINAL.stop if dynamic else capture_phase * COUNT
                        need(re.findall(r'CUBE_TRIPLET_ARM frame=(\d+)', text) == [str(arm)],
                             'unexpected triplet trigger frame')
                        drs.check_pixels(report['pixels'], phase=capture_phase, frames_per_phase=COUNT)
                        if capture_phase is not None:
                            report['capture_phase'] = capture_phase
                print(json.dumps(report), flush=True)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                for path in (logfile, diagnostics, trace):
                    if path.is_file():
                        text = path.read_text(errors='replace')
                        if dynamic:
                            print('\n'.join(line for line in text.splitlines() if re.search(
                                r'BACKEND_DRAIN|DRS_CONTEXT|HUD_BOUNDARY_PROBE_STATS| HISTORY |CAMERA_MISS|'
                                r' CAMERA frame=|TRIPLET status=|FAIL |FALLBACK| ERROR ', line))[:3600], flush=True)
                        print(path.name, text[-1600:], flush=True)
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
    cli.add_argument('--runtime', type=Path, help='Wine tree to clone for --candidate')
    cli.add_argument('--size', type=cube.dimensions, default=cube.DEFAULT_SIZE, metavar='WIDTHxHEIGHT',
                     help='Output dimensions (default 3440x1440, max 3840x2160)')
    cli.add_argument('--ntdll', type=Path, help='Private Wine loader, defaults to DIR/ntdll.dll')
    cli.add_argument('--case', action='append', choices=('01', '11'))
    cli.add_argument('--pixels', metavar='PYTHON', help='Verify previous, generated and current RGB using Python with NumPy')
    cli.add_argument('--capture-phase', type=int, choices=range(5),
                     help='With --switch-presets --pixels, arm the one-shot capture in this zero-based phase')
    inputs = cli.add_mutually_exclusive_group()
    inputs.add_argument('--switch-presets', action='store_true', help='Switch render presets on one swapchain')
    inputs.add_argument('--dynamic-resolution', action='store_true',
                        help='Change the active viewport per frame in one upscaler and FG context')
    cli.add_argument('--build-only', action='store_true')
    # cube.stage also handles standalone SDK tests with their own runtime.
    cli.set_defaults(standalone_316=None)
    args = cli.parse_args()
    if args.capture_phase is not None and (not args.switch_presets or not (args.pixels or args.build_only)):
        cli.error('--capture-phase requires --switch-presets and --pixels (or --build-only)')
    if args.pixels:
        if args.build_only:
            cli.error('--pixels requires a runtime test')
        try:
            subprocess.run([args.pixels, '-B', '-c', 'import numpy'], check=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            cli.error(f'--pixels requires a Python interpreter with NumPy ({exc})')
    try:
        dimensions = cube.sizes(args.size, None)
        if args.dynamic_resolution:
            drs.schedule(dimensions)
    except ValueError as exc:
        cli.error(str(exc))
    if args.runtime and not args.candidate:
        cli.error('--runtime requires --candidate')
    args.case = args.case or (['11'] if args.dynamic_resolution else ['01', '11'])
    need(len(set(args.case)) == len(args.case), 'duplicate case')
    need(args.build_only or args.candidate or args.automatic_runtime, 'provide --candidate or --automatic-runtime')
    need(not args.automatic_runtime or not args.ntdll, 'use the runtime’s own ntdll for automatic mode')
    args.direct = args.candidate / cube.FG if args.candidate else None
    args.omit_metal = False
    config = {} if args.build_only else json.loads((ROOT / '.local/fg401/inputs.json').read_text())
    build_profile = partial(build, dimensions=dimensions, switch=args.switch_presets, dynamic=args.dynamic_resolution,
                            capture_phase=args.capture_phase)
    staged = None
    with tempfile.TemporaryDirectory(dir=None if args.build_only else BUILD, prefix='profile-fg-') as name:
        work = Path(name).resolve()
        if args.automatic_runtime and not args.build_only:
            game = work / 'game'
            game.mkdir()
            build_profile(game / EXE)
            subprocess.run(['/bin/cp', '-cR', args.automatic_runtime.resolve(strict=True), work / 'runtime'], check=True)
            for name in ('scene_ffx_gamepath.hlsl', 'amd_fidelityfx_upscaler_dx12.dll', 'dxcompiler.dll', 'dxil.dll'):
                shutil.copyfile(Path(config['scene']) / name, game / name)
            for name in (cube.LOADER, cube.FG):
                shutil.copyfile(SDK / 'signedbin' / name, game / name)
        else:
            with patch.object(cube, 'EXE', EXE), patch.object(cube, 'build', build_profile):
                staged = cube.stage(work, args, config)
        if not args.build_only:
            if (args.automatic_runtime or args.runtime) and (work / 'runtime/lib/d3dmetal').is_dir():
                config['d3dmetal'] = str(work / 'runtime/lib/d3dmetal')
            run(work, config, args.case, dimensions, staged, automatic=bool(args.automatic_runtime),
                pixels=args.pixels, switch=args.switch_presets, dynamic=args.dynamic_resolution,
                capture_phase=args.capture_phase)
