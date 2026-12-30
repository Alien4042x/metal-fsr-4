#!/usr/bin/env python3
"""Exercise the game-owned AMD swapchain in an isolated Wine prefix on macOS.

python3 experimental/fg402/native_cube.py --candidate DIR --case 01 --case 11
python3 experimental/fg402/native_cube.py --candidate DIR --case 01 --size 2560x1440

For a packaged Wine with automatic DLL selection and a local game SDK pair:
python3 experimental/fg402/native_cube.py --runtime WINE --standalone-316 PROVIDERS --case 10 --case 11
This variant delay-loads D3D12 and opens standalone providers at runtime.
Both cases keep the original 3.1.6 swapchain with sharpening off.
Case 10 leaves FG to the game. Case 11 requests the 4.0.2 upgrade.

DIR supplies amd_fidelityfx_loader_dx12.dll, dxgi.dll and ntdll.dll. Optional
metal-fg.dylib and metal-fsr4.dylib in DIR take precedence over release copies.
Use --runtime to select the Wine tree cloned for this run. Case digits select
our upscaler and our FG respectively. The simulated game always asks for FG.
Runs use the local fg401/inputs.json fixture, a profile-scoped Wine loader and latest
package assets. --build-only needs just the SDK headers and LLVM-MinGW.
Use --null-generation-callback to check that game-recorded interpolation
stays on the original provider even when FG 4.0.2 is requested.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT.parents[1] / 'build/metal-fsr4'
SDK = ROOT / 'src/vendor/fsr-sdk'
LOADER = 'amd_fidelityfx_loader_dx12.dll'
FG = 'amd_fidelityfx_framegeneration_dx12.dll'
EXE = 'native-cube.exe'
FRAMES = 8
DEFAULT_SIZE = (3440, 1440)
MAX_SIZE = (3840, 2160)


def need(ok, what):
    if not ok:
        raise ValueError(what)


def win(path):
    return 'Z:' + str(path.resolve()).replace('/', '\\')


def dimensions(value):
    if not re.fullmatch(r'[1-9][0-9]{0,3}x[1-9][0-9]{0,3}', value):
        raise argparse.ArgumentTypeError('expected WIDTHxHEIGHT in pixels')
    return tuple(map(int, value.split('x')))


def sizes(size, render_size):
    width, height = size
    need(32 <= width <= MAX_SIZE[0] and 24 <= height <= MAX_SIZE[1],
         'output must be between 32x24 and 3840x2160')
    rw, rh = render_size or (width // 2, height // 2)
    need(1 <= rw <= width and 1 <= rh <= height, 'render size must fit the output')
    return dict(WF_CUBE_WIDTH=str(width), WF_CUBE_HEIGHT=str(height),
                WF_CUBE_RENDER_WIDTH=str(rw), WF_CUBE_RENDER_HEIGHT=str(rh))


def outside_fg_model(dimensions):
    width, height = (int(dimensions['WF_CUBE_' + key]) for key in ('WIDTH', 'HEIGHT'))
    return not (1280 <= width <= 3840 and 720 <= height <= 2160 and width % 2 == height % 2 == 0)


def check_sizes(log, dimensions):
    output = dimensions['WF_CUBE_WIDTH'] + 'x' + dimensions['WF_CUBE_HEIGHT']
    render = dimensions['WF_CUBE_RENDER_WIDTH'] + 'x' + dimensions['WF_CUBE_RENDER_HEIGHT']
    actual = re.findall(r'READY direct_ffx_cube output=(\d+x\d+) render=(\d+x\d+) ', log)
    need(actual == [(output, render)], f'expected output={output} render={render}, got {actual}')
    return dict(output=output, render=render)


def build(exe, standalone=False):
    scene = (ROOT / 'experimental/cube/scene.cpp').read_text()
    include = '#include "present.hpp"'
    need(scene.count(include) == 1, 'Cube FG entry changed')
    scene = scene.replace(include, '#include "native_cube.hpp"')
    # First-use shader compilation can take longer than the stock 60 s cap.
    limit = 'option("WF_CUBE_SECONDS",20,1,60)'
    need(scene.count(limit) == 1, 'Cube time limit changed')
    scene = scene.replace(limit, 'option("WF_CUBE_SECONDS",20,1,120)')
    # Allow UHD in this fixture without changing other Cube tests.
    for axis, bounds, old, new in zip(('WIDTH', 'HEIGHT'), ('128,32', '96,24'), DEFAULT_SIZE, MAX_SIZE):
        limit = f'option("WF_CUBE_{axis}",{bounds},{old})'
        need(scene.count(limit) == 1, f'Cube {axis} limit changed')
        scene = scene.replace(limit, f'option("WF_CUBE_{axis}",{bounds},{new})')
    cxx = os.environ.get('MINGW_CXX', str(Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-static', '-municode',
                    '-DWF_FSR_SDK_240', '-DWF_FG402_CUBE', '-DWF_FSR412_LITE',
                    '-I', SDK, '-Isrc/runtime', '-Iexperimental/cube', '-Iexperimental/fg402',
                    '-x', 'c++', '-', '-o', exe, '-ld3d12', '-ldxgi', '-ldxguid', '-ld3dcompiler',
                    '-lpsapi', *(['-DWF_CUBE_STANDALONE_316', '-Wl,--delayload,d3d12.dll', '-ldelayimp']
                                 if standalone else [])], input=scene.encode(), cwd=ROOT, check=True)


def check(log, rows, case, fallback, recreate=False, legacy=False, gap=False, sdk_async=False, manual=False):
    need(log.count(f'PASS direct_ffx_cube frames={FRAMES} ') == 1 and 'FAIL ' not in log,
         'incomplete Cube run')
    need(not any(marker in log for marker in ('FG_PROVIDER_SWITCH', 'FG_GAME_FATAL', 'FG_NATIVE_FAILED')),
         'unexpected generator failure or provider switch')
    need(log.count('NATIVE_RECREATED frame=4') == int(recreate), 'unexpected context lifetime')
    need(log.count('NATIVE_CAMERA_GAP frame=4') == int(gap), 'unexpected camera gap')
    need(re.findall(r'FG_SCHEDULING async=([01])', log) == [str(int(sdk_async))] * (1 + int(recreate)),
         'unexpected SDK scheduling mode')
    prepares = re.findall(r'NATIVE_LEGACY_CAMERA frame=(\d+) rc=0\b', log)
    need([int(i) for i in prepares] == (list(range(FRAMES)) if legacy else []),
         'expected the game camera descriptor at each prepare')
    route = re.findall(r'NATIVE_ROUTE automatic_dxgi=([01])', log)
    need(route == ['0'], f'game-owned FG must keep the original DXGI, got {route}')
    need(len(rows) == FRAMES, 'missing frame rows')
    up = int(case[0])
    for i, row in enumerate(rows):
        need([int(row[k]) for k in ('frame', 'backend', 'fsr4_dispatches', 'original_dispatches')] ==
             [i, 4 if up else 3, (i + 1) * up, (i + 1) * (1 - up)], 'unexpected upscaler dispatch')
    if manual:
        configs = re.findall(r'NATIVE_CONFIG id=(\d+) callback=0 user=0 present=1 flags=0 rc=0\b', log)
        need(len(configs) == log.count('NATIVE_CONFIG ') and [int(i) for i in configs] == list(range(FRAMES)),
             f'invalid manual dispatch configuration {configs}')
        need('NATIVE_CALLBACK ' not in log and 'FG_CALLBACK_DISPATCH' not in log,
             'unexpected game generation callback in manual mode')
    marker = 'NATIVE_MANUAL' if manual else 'NATIVE_CALLBACK'
    callbacks = re.findall(marker + r' id=(\d+) rc=0 generated=1 query=0 provider=([\d.]+)\s', log)
    expected = '4.0.2' if case[1] == '1' and not fallback and not manual else '3.1.6'
    ids = [int(i) for i, _ in callbacks]
    need(len(callbacks) == log.count(marker + ' ') and ids == list(range(FRAMES)),
         f'expected one generation per frame, got {ids}')
    providers = ['3.1.6' if gap and i == 4 else expected for i in ids]
    if manual:
        need('FG_NATIVE_BEGIN' not in log and 'FG_AUTO provider=4.0.2' not in log,
             'game-owned dispatch must never initialize the ML graph')
    need([v for _, v in callbacks] == providers, f'expected FG {providers}, got {callbacks}')
    if gap and expected == '4.0.2':
        need(log.count('FG_AUTO provider=original reason=camera_missing') == 1, 'missing camera fallback')
    totals = re.findall(r'FG_PRESENT_TOTAL real=\d+ generated=(\d+) failures=(\d+)', log)
    need(totals and totals[-1] == (str(FRAMES), '0'), 'missing final SDK drain')
    if manual:
        presented = re.findall(r'NATIVE_PRESENT id=(\d+) generated=([01]) rc=0\b', log)
        need(len(presented) == log.count('NATIVE_PRESENT ') and
             sorted(presented) == [(str(i), g) for i in ids for g in ('0', '1')],
             f'expected both original and generated presents per SDK frame, got {presented}')
        need(f'FG_PRESENT_TOTAL real={FRAMES} generated={FRAMES} failures=0' in log, 'incomplete manual drain')
    done = re.findall(r'FG_NATIVE_DONE sequence=(\d+) frame=(\d+) metal=182 dx12=9\b', log)
    accelerated = [i for i in ids if providers[i] == '4.0.2']
    wanted = []
    for first in ([0, 4] if recreate else [0]):
        chunk = [i for i in accelerated if not recreate or first <= i < first + 4]
        wanted.extend((str(n + 1), str(i)) for n, i in enumerate(chunk))
    need(len(done) == log.count('FG_NATIVE_DONE ') and done == wanted, f'unexpected fast graph {done}')
    report = dict(case=case, upscaler='4.1.2' if up else 'original', fg=expected,
                  originals=len(rows), generated=len(ids), fast=len(done), recreate=recreate, legacy_camera=legacy,
                  camera_gap=gap, sdk_async=sdk_async)
    if manual:
        report.update(manual=True, providers=providers, present_callbacks=len(presented))
    return report


def stage_library(candidate, fallback, target):
    source = candidate / target.name
    try:
        source.lstat()
    except FileNotFoundError:
        source = fallback / target.name
    need(source.is_file() and source.stat().st_size, f'empty or invalid library: {source}')
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    shutil.copyfile(source, target)
    need(hashlib.sha256(target.read_bytes()).hexdigest() == digest, f'library copy mismatch: {source}')
    return dict(source=str(source.resolve()), sha256=digest)


def stage(root, args, cfg):
    runtime, game = root / 'runtime', root / 'game'
    game.mkdir()
    build(game / EXE, bool(args.standalone_316))
    if args.build_only:
        return
    source = Path(args.runtime or cfg['runtime']).resolve(strict=True)
    need(not root.is_relative_to(source) and not runtime.exists() and not runtime.is_symlink() and
         all((source / 'bin' / name).is_file() for name in ('wine', 'wineserver')), 'expected a Wine root')
    subprocess.run(['/bin/cp', '-cR', source, runtime], check=True)
    if args.standalone_316:
        for name in ('scene_ffx_gamepath.hlsl', 'dxcompiler.dll', 'dxil.dll'):
            shutil.copyfile(Path(cfg['scene']) / name, game / name)
        for name in ('amd_fidelityfx_upscaler_dx12.dll', FG):
            shutil.copyfile(args.standalone_316 / name, game / name)
        return
    lib = runtime / 'lib/wine'
    ntdll = lib / 'aarch64-windows/ntdll.dll'
    need(ntdll.is_file() and ntdll.resolve() == ntdll,
         'expected private Wine runtime')
    ntdll.unlink()
    shutil.copyfile(args.ntdll or args.candidate / 'ntdll.dll', ntdll)
    package = lib / 'fg-4.0.2'
    need(not package.is_symlink(), 'expected a private FG package')
    package.mkdir(exist_ok=True)
    release = ROOT / 'release/lib'
    # A packaged Wine can already contain these files. Never write through
    # links or leave an old library active in the missing-Metal test.
    for name in ('amdxc64.dll', FG, 'metal-fg.dylib', 'dxgi.dll'):
        (package / name).unlink(missing_ok=True)
    # Keep the original SDK provider separate from the Wine forwarder with
    # the same filename. Never mix a partial candidate pair with release/.
    pair = args.candidate / 'fg-4.0.2'
    if not pair.exists() and not pair.is_symlink():
        pair = release / 'wine/fg-4.0.2'
    libraries = {name: stage_library(pair, pair, package / name) for name in ('amdxc64.dll', FG)}
    libraries['dxgi.dll'] = stage_library(args.candidate, args.candidate, package / 'dxgi.dll')
    fsr = lib.parent / 'metal-fsr4.dylib'
    fsr.unlink(missing_ok=True)
    libraries[fsr.name] = stage_library(args.candidate, release, fsr)
    if not args.omit_metal:
        fg = package / 'metal-fg.dylib'
        libraries[fg.name] = stage_library(args.candidate, release / 'wine/fg-4.0.2', fg)
    for arch in ('x86_64-windows', 'aarch64-windows'):
        pe = root / 'package' / arch
        pe.mkdir(parents=True)
        for src, name in [(args.candidate / LOADER, LOADER), (args.direct, FG)]:
            if not src:
                continue
            shutil.copyfile(src, pe / name)
            if (pe / name).read_bytes()[64:81] != b'Wine builtin DLL\0':
                subprocess.run([runtime / 'bin/winebuild', '--builtin', pe / name], check=True)
            installed = lib / arch / name
            if installed.exists() or installed.is_symlink():
                need(installed.parent.resolve() == installed.parent, 'expected a private Wine DLL directory')
                installed.unlink()
                shutil.copyfile(pe / name, installed)
    for name in ('scene_ffx_gamepath.hlsl', 'amd_fidelityfx_upscaler_dx12.dll', 'dxcompiler.dll', 'dxil.dll'):
        shutil.copyfile(Path(cfg['scene']) / name, game / name)
    for name in (LOADER, FG):
        shutil.copyfile(SDK / 'signedbin' / name, game / name)
    shutil.copyfile(game / LOADER, game / 'original-loader.dll')
    if args.direct:
        shutil.copyfile(game / FG, game / 'original-fg.dll')
    return libraries


def run(root, args, cfg, libraries):
    wine, server = (root / 'runtime/bin' / name for name in ('wine', 'wineserver'))
    prefix, game = root / 'prefix', root / 'game'
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'LOGNAME', 'LANG', 'TMPDIR', 'PATH') if k in os.environ}
    env.update(WINEPREFIX=str(prefix), WINEUSYNC='1', WINE_X64_TRANSLATOR='apple', WINEDEBUG='-all,err+all',
               GRAPHICS_BACKEND='d3dmetal', D3DMETAL_RUNTIME_DIR=cfg['d3dmetal'],
               CROSSARCH_RUNTIME_DIR=cfg['d3dmetal'],
               WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=')
    if args.standalone_316 or (args.runtime and (root / 'runtime/lib/d3dmetal').is_dir()):
        backend = str(root / 'runtime/lib/d3dmetal')
        env.update(D3DMETAL_RUNTIME_DIR=backend, CROSSARCH_RUNTIME_DIR=backend)
    need(not prefix.exists() and not prefix.is_symlink(), 'expected an unused prefix')
    try:
        for command in (('wineboot.exe', '-i'), ('reg.exe', 'add', rf'HKCU\Software\Wine\AppDefaults\{EXE}',
                          '/v', 'Version', '/d', 'win11', '/f')):
            setup = subprocess.run([wine, *command], cwd=game, env=env, timeout=60,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            need(setup.returncode == 0, f'{command[0]} failed ({setup.returncode}): '
                 + setup.stdout[-1200:].decode(errors='replace'))
        probe = dict(env, **args.dimensions, WF_CUBE_MENU_AB='1', WF_CUBE_VISIBLE='0',
                     WF_CUBE_FRAMES=str(FRAMES), WF_CUBE_SECONDS='120')
        if args.standalone_316:
            # Exercise the actual Wine package, with no AMD path or load-order overrides.
            probe.update(WF_CUBE_DIRECT_FG='1', METAL_FSR4_TRACE='1')
        else:
            probe.update(WINEDLLPATH=str(root / 'package'),
                         METAL_FSR4_ORIGINAL_LOADER=win(game / 'original-loader.dll'),
                         METAL_FSR4_LIBRARY='\\??\\' + win(root / 'runtime/lib/metal-fsr4.dylib'))
            probe['WINEDLLOVERRIDES'] += ';amd_fidelityfx_loader_dx12=b;amd_fidelityfx_upscaler_dx12=n'
        if args.direct:
            probe.update(WF_CUBE_DIRECT_FG='1', METAL_FSR4_TRACE='1',
                         METAL_FSR4_ORIGINAL_FG=win(game / 'original-fg.dll'))
            # Only the game's imported basename passes through the builtin.
            bundled = win(root / 'runtime/lib/wine/fg-4.0.2' / FG).removesuffix('.dll')
            probe['WINEDLLOVERRIDES'] += ';' + bundled + '=n'
        if args.recreate:
            probe['WF_CUBE_RECREATE'] = '1'
        if args.legacy_camera:
            probe['WF_CUBE_LEGACY_CAMERA'] = '1'
        if args.camera_gap:
            probe['WF_CUBE_CAMERA_GAP'] = '1'
        if args.sdk_async:
            probe['WF_CUBE_SDK_ASYNC'] = '1'
        if args.null_generation_callback:
            probe['WF_CUBE_NULL_GENERATION_CALLBACK'] = '1'
        if not args.standalone_316:
            probe['WINEDLLOVERRIDES'] += ';amd_fidelityfx_framegeneration_dx12=' + ('b,n' if args.direct else 'n')
        for case in args.case:
            output = root / case
            output.mkdir()
            options = dict(probe, Enabled_Metal_FSR4=case[0], Enabled_Metal_FG=case[1],
                           WF_CUBE_PROVIDER='fsr4' if case[0] == '1' else 'original31',
                           FSR_LAB_OUTPUT_DIR=win(output))
            if args.standalone_316 and case == '10':
                # The launcher omits this switch when the user keeps Game default.
                del options['Enabled_Metal_FG']
            # The bridge writes diagnostics to stdout while the presentation
            # thread reports frame IDs on stderr. A shared file can interleave
            # even the digits of a single ID under Wine.
            logfile, events = output / 'cube.log', output / 'events.log'
            def read_logs():
                return '\n'.join(path.read_text(errors='replace') for path in (logfile, events))
            try:
                with logfile.open('xb') as log, events.open('xb') as event_log:
                    result = subprocess.run([wine, game / EXE], cwd=game, env=options, stdin=subprocess.DEVNULL,
                                            stdout=log, stderr=event_log, timeout=145)
                text = read_logs()
                need(result.returncode == 0, f'Cube exited with {result.returncode}')
                if args.standalone_316:
                    need(text.count('NATIVE_SWAP version=3.1.6') == 1, 'unexpected swapchain')
                    need('DLL_NATIVE_READY own_transport=1 scene_callback=0 model=4.1.2' in text,
                         'missing Metal upscaler')
                    need(re.findall(r'DLL_NATIVE_FRAME frame=(\d+) gpu_ms=', text) ==
                         [str(n + 1) for n in range(FRAMES)], 'missing Metal output')
                if args.standalone_316 and case == '10':
                    # Check() below also requires a successful original provider
                    # query and a generated frame for every input frame.
                    need('FG_FORWARD ready=' not in text and 'FG_NATIVE_BEGIN' not in text,
                         'upscaler-only mode intercepted game-owned FG')
                elif args.direct or args.standalone_316:
                    need('FG_FORWARD ready=1 upgrade_requested=' + case[1] in text, 'standalone FG route missing')
                unsupported = outside_fg_model(args.dimensions)
                if unsupported:
                    need('FG_NATIVE_BEGIN' not in text, 'unsupported display initialized a Metal graph')
                with (output / 'frames.csv').open() as f:
                    report = check(text, list(csv.DictReader(f)), case, args.omit_metal or unsupported, args.recreate,
                                   args.legacy_camera, args.camera_gap, args.sdk_async, args.null_generation_callback)
                report.update(check_sizes(text, args.dimensions))
                if libraries:
                    report['staged_libraries'] = libraries
                print(json.dumps(report), flush=True)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                text = read_logs()
                details = [line for line in text.splitlines() if re.search(
                    r'READY direct_ffx_cube|NATIVE_|FG_AUTO|FG_PRESENT_TOTAL|FAIL|FATAL|error|err:|_FALLBACK|shader replacement 78', line)]
                print('\n'.join(details[:72]), text[-1400:], sep='\n', flush=True)
                raise
    finally:
        if prefix.is_dir() and not prefix.is_symlink():
            for opt in ('-k', '-w'):
                subprocess.run([server, opt], env=env, check=opt == '-w', timeout=30)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--candidate', type=Path, help='Directory with the test DLLs')
    cli.add_argument('--runtime', type=Path, help='Wine tree to clone, required for --standalone-316')
    cli.add_argument('--size', type=dimensions, default=DEFAULT_SIZE, metavar='WIDTHxHEIGHT',
                     help='Output dimensions (default 3440x1440, max 3840x2160)')
    cli.add_argument('--render-size', type=dimensions, metavar='WIDTHxHEIGHT',
                     help='Render dimensions (default half of each output dimension)')
    cli.add_argument('--standalone-316', type=Path, help='Standalone upscaler and FG DLLs, swapchain 3.1.6')
    cli.add_argument('--ntdll', type=Path, help='Override the private Wine loader under test')
    cli.add_argument('--direct', type=Path, help='Test the standalone game FG DLL entry')
    cli.add_argument('--case', action='append', choices=('00', '10', '01', '11'))
    cli.add_argument('--omit-metal', action='store_true', help='Require fallback if metal-fg.dylib is absent')
    cli.add_argument('--recreate', action='store_true', help='Replace the FG effect after frame 3')
    cli.add_argument('--legacy-camera', action='store_true', help='Send Prepare with an attached CameraInfo')
    cli.add_argument('--camera-gap', action='store_true', help='Drop CameraInfo on frame 4 and require recovery')
    cli.add_argument('--sdk-async', action='store_true', help='Allow asynchronous workloads on the game swapchain')
    cli.add_argument('--null-generation-callback', action='store_true',
                     help='Use game-recorded interpolation commands and a game present callback')
    cli.add_argument('--build-only', action='store_true')
    args = cli.parse_args()
    try:
        args.dimensions = sizes(args.size, args.render_size)
    except ValueError as exc:
        cli.error(str(exc))
    if args.camera_gap:
        need(not args.recreate, 'camera loss requires a continuous context')
        args.legacy_camera = True
    if args.standalone_316:
        need(not (args.candidate or args.ntdll or args.direct or args.omit_metal),
             'the packaged runtime supplies all adapters')
        need(args.build_only or args.runtime, 'provide --runtime')
        args.case = args.case or ['11']
        need(all(c in ('10', '11') for c in args.case), 'standalone test requires the FSR 4 upscaler')
    else:
        args.case = args.case or ['00', '10', '01', '11']
        need(args.build_only or args.candidate is not None, 'provide --candidate')
    need(len(set(args.case)) == len(args.case), 'duplicate case')
    config = {} if args.build_only else json.loads((ROOT / '.local/fg401/inputs.json').read_text())
    with tempfile.TemporaryDirectory(dir=None if args.build_only else BUILD, prefix='native-cube-') as name:
        work = Path(name).resolve()
        staged = stage(work, args, config)
        if not args.build_only:
            run(work, args, config, staged)
