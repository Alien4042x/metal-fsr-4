#!/usr/bin/env python3
"""KCD2 Steam session for the static-camera FG 4.0.1 fast diagnostic.

Use check NAME, steam NAME, then game NAME when Steam is ready. Steam owns
the child game's Wine output in steam.log. game.log records the IPC request.
The per-run package and original loader cache stay outside the bottle.
"""
import argparse
import hashlib
import importlib.util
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
PROJECT = Path(__file__).resolve().parents[4]
BASE = PROJECT / '.local/hud-probe/kcd2-fg401'
PREFIX = Path(os.environ.get('WF_KCD_BOTTLE', Path.home() / 'Hedera/Steam')).expanduser().resolve()
STEAM = PREFIX / 'drive_c/Program Files (x86)/Steam/steam.exe'
GAME = STEAM.parent / 'steamapps/common/KingdomComeDeliverance2'
KCD = GAME / 'Bin/Win64MasterMasterSteamPGO/KingdomCome.exe'
DXGI = BASE / 'dxgi.dll'


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


probe = module('probe', PROJECT / 'experimental/fg401/probe.py')
fsr = module('fsr4_env', PROJECT / 'tools/fsr4-env.py')
win, need = probe.win, probe.need
TAIL = probe.OUT / 'tail/game.dylib'
FG = probe.SDK / probe.FG


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def common_inputs():
    raw = json.loads((probe.OUT / 'inputs.json').read_text())
    cfg = {k: Path(raw[k]).resolve(strict=True)
           for k in ('runtime', 'd3dmetal', 'native', 'loader', 'assets')}
    for name in ('wine', 'wineserver', 'wine-bin'):
        path = cfg['runtime'] / 'bin' / name
        need(path.is_file() and os.access(path, os.X_OK), f'missing executable {path}')
    for path in (cfg['loader'], cfg['native'], TAIL, cfg['d3dmetal'] / 'wine/aarch64-windows/dxgi.dll',
                 cfg['assets'] / 'shaders/fsr4_metal_temporal.metal',
                 cfg['assets'] / 'shaders/wine_temporal_batch_convolutions.metal'):
        need(path.is_file() and path.stat().st_size, f'missing or empty input {path}')
    return cfg


def inputs():
    cfg = common_inputs()
    raw = json.loads((probe.OUT / 'inputs.json').read_text())
    cfg.update({k: Path(raw[k]).resolve(strict=True) for k in ('driver', 'shaders')})
    probe.checked(FG, probe.SPECS['provider_sha256'])
    probe.checked(cfg['driver'], probe.DRIVER)
    need(cfg['driver'].name == 'amdxcffx64.dll', 'wrong driver basename')
    shaders = cfg['shaders']
    names = {s['lowered_file'] for s in probe.SPECS['shaders']}
    need(shaders.name == 'fg401-shaders' and len(names) == 78 and
         names == {f.name for f in shaders.glob('*.bin')}, 'expected exactly 78 reference shaders')
    for s in probe.SPECS['shaders']:
        need(s['lowered_file'] == s['sha256'] + '.bin', 'invalid reference filename')
        probe.checked(shaders / s['lowered_file'], s['lowered_sha256'])
    return cfg


def build_adapter(path, driver):
    # The cube adapter uses APPLICATION_DIR | SYSTEM32. The game has neither
    # file, so compile just this call with the checked absolute driver path.
    src = (probe.HERE / 'adapter.cpp').read_text()
    old = 'LoadLibraryExW(L"amdxcffx64.dll",nullptr,'
    need(src.count(old) == 1, 'unexpected adapter driver lookup')
    src = src.replace(old, 'LoadLibraryExW(L' + json.dumps(win(driver)) + ',nullptr,')
    cxx = os.environ.get('MINGW_CXX', str(Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2', '-static',
                    '-shared', '-x', 'c++', '-', '-o', path, '-luuid'], input=src.encode(), check=True)
    need(win(driver).encode('utf-16-le') in path.read_bytes(), 'adapter missing pinned driver path')


def check_queue_pair(loader, data):
    # Check both halves before staging. The smoke run also verifies the live binding.
    symbol = b'WfFgBindQueueObserver\0'
    need(symbol in loader, 'rebuild the upscaler loader for the shared queue observer')
    need(symbol in data, 'rebuild DXGI for the shared queue observer')
    for key in ('METAL_FG401_GAME', 'METAL_FG_PRESENT_LOG'):
        need(key.encode() in data or key.encode('utf-16-le') in data, f'DXGI lacks {key}')


def stage(run, cfg):
    data = DXGI.read_bytes()
    loader = cfg['loader'].read_bytes()
    check_queue_pair(loader, data)
    (run / 'dxgi.dll').write_bytes(data)
    for arch in ('x86_64', 'aarch64'):
        dest = run / 'package/lib/wine' / (arch + '-windows')
        dest.mkdir(parents=True)
        (dest / probe.LOADER).write_bytes(loader)
    build_adapter(run / 'amdxc64.dll', cfg['driver'])


def environment(run, cfg, prefix=PREFIX, exe=KCD.name):
    env = {k: os.environ[k] for k in ('HOME', 'USER', 'LOGNAME', 'PATH', 'TMPDIR', 'LANG') if k in os.environ}
    env.update(
        WINEPREFIX=str(prefix), WINE_X64_TRANSLATOR='apple', WINEUSYNC='1',
        GRAPHICS_BACKEND='d3dmetal', D3DMETAL_RUNTIME_DIR=str(cfg['d3dmetal']),
        CROSSARCH_RUNTIME_DIR=str(cfg['d3dmetal']), WINEDEBUG='-all,err+all,+pid,+loaddll',
        WINEDLLOVERRIDES='dxgi=n,b;nvapi=b;nvapi64=b;nvngx=b;amdxc64,amdxcffx64,amd_fidelityfx_framegeneration_dx12=n',
        WINE_DXGI_PROXY_DLL=win(run / 'dxgi.dll'), WINE_DXGI_PROXY_EXE=exe,
        D3DMETAL_UPSCALER_PROFILE='nvidia', D3DM_VENDOR_ID='4318', D3DM_DEVICE_ID='10370',
        D3DM_DEVICE_DESCRIPTION='NVIDIA GeForce RTX 4080',
        MTL_HUD_ENABLED='1', MTL_HUD_LOG_ENABLED='1',
        METAL_FSR4_ASSET_ROOT=str(cfg['assets']), METAL_FSR4_NEURAL_HEIGHT='720', METAL_FSR4_UPGRADE31='1',
        METAL_FSR4_TRACE='0', METAL_FSR4_TRACE_DIR=win(run),
        METAL_FG_DXGI_BACKEND=win(cfg['d3dmetal'] / 'wine/aarch64-windows/dxgi.dll'),
        METAL_FG_CAPTURE_HUDLESS='1', METAL_FG_REQUIRE_EARLY_HUDLESS='1', METAL_FG_HUD_QUEUE_BOUNDARY='1',
        METAL_FG_TRACE_PATH=win(run / 'dxgi.log'), METAL_FG_PRESENT_LOG=win(run / 'cadence.csv'),
        # Select the same pre-HUD boundary in the loader and DXGI.
        # DXGI selects only the ML provider when METAL_FG401_GAME is set.
        Enabled_Metal_FG='1', METAL_FSR4_FG='amd', METAL_FG401_GAME='1', MLFG_UPGRADE='1',
        METAL_FG401_CAMERA='static-test', METAL_FSR4_ORIGINAL_FG=win(FG),
        METAL_FG401_ADAPTER=win(run / 'amdxc64.dll'), METAL_FG401_ASSET_ROOT=win(cfg['shaders'].parent),
        WF_FG401_TAIL='fast', WF_FG401_TAIL_LIB='\\??\\' + win(TAIL))
    need(len(env['METAL_FG_PRESENT_LOG']) < 260, 'cadence path exceeds MAX_PATH')
    if exe == 'profile-cube.exe':
        env['METAL_FG401_WAIT_READY']='1'
    return env


def wrapped(run, cfg, env, game):
    args = argparse.Namespace(game=game, bottle=None, prefix_cache=False,
                              package=run / 'package', library=cfg['native'])
    # Use fsr4-env's original loader map and checks. Relocate its cache into
    # this run without using --prefix-cache on the live Steam bottle.
    with patch.object(fsr, 'PROJECT', run), patch.dict(os.environ, env, clear=True):
        launch, count = fsr.launch_environment(args)
    need(count == 1, f'expected one game loader, found {count}')
    return launch


def manifest(run, cfg, env):
    loader = sha(cfg['loader'])
    for arch in ('aarch64', 'x86_64'):
        d = run / 'package/lib/wine' / (arch + '-windows')
        need({p.name for p in d.iterdir()} == {probe.LOADER} and sha(d / probe.LOADER) == loader,
             f'unexpected {arch} package contents')
    return dict(paths={k: str(v) for k, v in cfg.items()}, native=sha(cfg['native']), loader=loader,
                dxgi=sha(run / 'dxgi.dll'), adapter=sha(run / 'amdxc64.dll'), provider=sha(FG),
                driver=probe.DRIVER, shaders=78, tail={**{k:v for k,v in probe.tail_hashes('fast').items() if k!='tail.dylib'}, 'game.dylib':sha(TAIL)},
                environment={k: v for k, v in env.items() if k.startswith(
                    ('METAL_', 'MTL_', 'WF_', 'WINE', 'Enabled_', 'MLFG_', 'D3DM', 'CROSSARCH'))})


def run_dir(name, category='runs'):
    need(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,62}', name), 'invalid run name')
    root = BASE / category
    root.mkdir(parents=True, exist_ok=True)
    need(not root.is_symlink() and not (root / name).is_symlink(), 'unexpected run symlink')
    return root / name


def steam_command(cfg, action):
    return [cfg['runtime'] / 'bin/wine', STEAM] + (['-applaunch', '1771300'] if action == 'game' else [])


def launch(run, cfg, env, action):
    # A running Windows Steam would handle -applaunch with its own environment.
    # Native macOS Steam has a separate process and IPC namespace.
    if action == 'steam':
        commands = subprocess.check_output(['/bin/ps', '-ax', '-o', 'command='], text=True, errors='replace')
        need(not re.search(r'(?im)(?:^|[\\/])steam\.exe(?:["\s]|$)', commands), 'Windows Steam is already running')
    else:
        pid = int((run / 'steam.pid').read_text())
        need(pid > 1, 'incorrect Steam pid')
        os.kill(pid, 0)
        with (run / 'steam.log').open('rb') as log:
            need(any(b'trace:loaddll:build_module Loaded' in row and b'\\steam.exe"' in row.lower()
                     for row in log), 'Steam has not loaded in this session')
    with (run / (action + '.log')).open('xb') as log:
        proc = subprocess.Popen(steam_command(cfg, action), cwd=STEAM.parent, env=env, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    (run / (action + '.pid')).write_text(f'{proc.pid}\n')
    print(f'{action} pid={proc.pid} log={log.name} (game Wine output in steam.log)')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'steam', 'game'])
    parser.add_argument('name')
    parser.add_argument('--dry-run', action='store_true', help='stage and validate in a disposable directory only')
    args = parser.parse_args()
    cfg = inputs()
    need(STEAM.is_file() and KCD.is_file(), 'Steam or KCD2 missing from the Hedera bottle')
    probe.checked(KCD.with_name(probe.FG), probe.SPECS['provider_sha256'])
    run = run_dir(args.name)
    if args.dry_run:
        with tempfile.TemporaryDirectory(dir=BASE, prefix='dry-') as tmp:
            d = Path(tmp)
            stage(d, cfg)
            env = wrapped(d, cfg, environment(d, cfg), GAME)
            record = manifest(d, cfg, env)
            print(f"Dry run, 78 shaders, {len(record['tail'])} fast inputs, both loader paths, no Wine.")
            for action in ('steam', 'game'):
                print(action, *steam_command(cfg, action))
        return
    if args.action == 'check':
        run.mkdir()
        try:
            stage(run, cfg)
            env = wrapped(run, cfg, environment(run, cfg), GAME)
            (run / 'check.json').write_text(json.dumps(manifest(run, cfg, env), indent=2) + '\n')
        except BaseException:
            shutil.rmtree(run)
            raise
        print(f'Prepared {run} (FG401 fast, static camera, 78 shaders, no Wine started)')
        return
    record = json.loads((run / 'check.json').read_text())
    env = wrapped(run, cfg, environment(run, cfg), GAME)
    need(manifest(run, cfg, env) == record, 'configuration or binaries changed, check a new run')
    launch(run, cfg, env, args.action)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'launch: {error}')
