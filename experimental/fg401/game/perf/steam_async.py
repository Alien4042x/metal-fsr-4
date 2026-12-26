"""Use the existing test Steam once. Never modify Steam or the installation."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
import cube

app, need = cube.app, cube.overlap.need


@contextmanager
def temporary_proxy(base, child, old, new):
    """Keep the original inode available until the test proxy has been loaded."""
    proxy = base / 'dxgi.dll'
    staged = child / 'candidate.dll'
    original = child / 'original.dll'
    enabled = child / 'enable'
    need(not proxy.is_symlink() and app.sha(proxy) == old and app.sha(staged) == new and new != old,
         'unexpected proxy version')
    enabled.touch(exist_ok=False)
    try:
        os.link(proxy, original)
        need(app.sha(original) == old and proxy.samefile(original), 'proxy changed before launch')
        os.replace(staged, proxy)
        try:
            yield
        finally:
            need(app.sha(proxy) == new and app.sha(original) == old, 'proxy changed, backup retained')
            os.replace(original, proxy)
            need(app.sha(proxy) == old, 'proxy restore failed')
            print('Restored original test proxy', flush=True)
    finally:
        enabled.unlink(missing_ok=True)


def verify_steam(base):
    pid = int((base / 'steam.pid').read_text())
    need(pid > 1, 'bad Steam PID')
    current = subprocess.check_output(['/bin/ps', '-p', str(pid), '-o', 'comm='], text=True).strip()
    need(Path(current).samefile(app.STEAM), 'wrong Steam process')
    listing = subprocess.check_output(['/bin/ps', '-ax', '-o', 'comm='], text=True, errors='replace')
    need(not re.search(r'(?im)(?:^|[\\/])KingdomCome\.exe\s*$', listing), 'KCD2 already running')
    need((base/'steam.log').stat().st_size > 0, 'no Steam log')
    print('Steam verified', pid, flush=True)


def stage(base, child, dll, lib, archive, record):
    data = dll.read_bytes()
    need(b'ASYNC_DONE sequence=' in data and b'WF_CUBE_BLOCK' not in data and
         'async-run'.encode('utf-16-le') in data, 'wrong game DLL')
    need(b'CUBE_PINNED zero_weights=' in lib.read_bytes() and
         b'CUBE_PASS frame=' not in lib.read_bytes(), 'wrong Metal library')
    cache, hashes = cube.stage(child, ('conv', 'round', 'late'))
    shutil.copyfile(lib, cache)
    target = cache.with_name('game-fast-v1.metalarc')
    shutil.copyfile(archive, target)
    shutil.copyfile(dll, child / 'candidate.dll')
    need(app.sha(target) == app.sha(archive) and app.sha(lib) == app.sha(cache), 'copy failure')
    for path in (cache, child/'cadence.csv'):
        need(len(app.win(path)) < 250, 'long path')
    info = dict(dxgi=app.sha(dll), previous=record['dxgi'], library=app.sha(cache), archive=app.sha(target),
                shaders=hashes('fast'), steam_pid=int((base/'steam.pid').read_text()))
    (child/'check.json').write_text(json.dumps(info, indent=2)+'\n')
    return info


def launch(args):
    cfg = app.inputs()
    base = app.run_dir(args.name)
    record = json.loads((base/'check.json').read_text())
    stored = record['environment']
    expected = app.manifest(base, cfg, stored)
    need(all(record[k] == v for k,v in expected.items()) and
         record.keys() - expected.keys() <= {'inherited_tail','diagnostic_mode'},
         'Steam inputs changed since startup')
    app.probe.checked(app.KCD.with_name(app.probe.FG), app.probe.SPECS['provider_sha256'])
    env = app.environment(base, cfg)
    for key in ('WINE_DXGI_PROXY_DLL','WINE_DXGI_PROXY_EXE','WINEPREFIX','MTL_HUD_ENABLED',
                'MTL_HUD_LOG_ENABLED','METAL_FG_TRACE_PATH','METAL_FG401_GAME','WF_FG401_TAIL'):
        need(stored[key] == env[key], 'wrong launch setting ' + key)
    need('METAL_FG401_ASYNC' not in stored and app.KCD.is_file(), 'unexpected game environment')
    env.update(stored)
    child = base/'async-run'
    need(not child.exists() and not child.is_symlink(), 'existing async-run, preserve it first')
    verify_steam(base)
    with tempfile.TemporaryDirectory(dir=base, prefix='async-stage-') as tmp:
        info = stage(base, Path(tmp), args.dll, args.pinned, args.archive, record)
        if args.dry_run:
            print('Staged and verified, no launch')
            return
        Path(tmp).rename(child)
    verify_steam(base)
    with temporary_proxy(base, child, info['previous'], info['dxgi']):
        log_offset = (base/'steam.log').stat().st_size
        (child/'offset.txt').write_text(str(log_offset)+'\n')
        with (child/'game.log').open('xb') as log:
            cmd = subprocess.Popen(app.steam_command(cfg, 'game'), cwd=app.STEAM.parent, env=env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        (child/'game.pid').write_text(str(cmd.pid)+'\n')
        print('Steam -applaunch 1771300', flush=True)
        start = time.monotonic()
        trace = child/'dxgi.log'
        while time.monotonic() - start < 90:
            if trace.exists():
                data = trace.read_text(errors='replace')
                need(' ERROR ' not in data, 'check FG startup log')
                if ' SWAP_READY sdk=1 queue=1' in data:
                    print(f'DXGI ready after {time.monotonic()-start:.2f} s', flush=True)
                    return
            time.sleep(.2)
        raise ValueError('no game swapchain confirmed within 90s')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    for flag in ('dll','pinned','archive'):
        cli.add_argument('--'+flag, type=Path, required=True)
    cli.add_argument('--dry-run', action='store_true')
    try:
        launch(cli.parse_args())
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f'Async launch: {exc}')
