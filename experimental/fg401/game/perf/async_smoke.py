"""Exercise the async game DXGI path in a hidden five-profile Cube fixture."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
import cube

app, probe, smoke = cube.app, cube.probe, cube.overlap.smoke
need = smoke.need


def separate_pinned(game):
    # Native stderr can interrupt a buffered Cube stdout line. Split only
    # complete timing records and retain both lines for marker validation.
    def split_marker(match):
        prefix, marker, suffix = match.groups()
        timing = prefix + suffix
        if re.fullmatch(r'INPUT_GATE \d+ \d+ \d+',timing) or re.fullmatch(r'SCENE_AUX_TIMING frame=\d+ work_ms=\d+\.\d+ previous_aux_ms=\d+\.\d+ '
                        r'memory_ms=\d+\.\d+ ui_ms=\d+\.\d+', timing):
            return marker + '\n' + timing
        return match.group()

    return re.sub(r'^((?:SCENE_AUX_TIMING|INPUT_GATE) [^\r\n]*)(CUBE_PINNED zero_weights=\d+)\r?\n([^\r\n]*)(?=\r?\n|\Z)',
                  split_marker, game, flags=re.MULTILINE)


def samples(trace, game):
    for data in (trace, game):
        need(not re.search(r'\b(?:ERROR|ASYNC_FALLBACK)\b', data), 'runtime error or async fallback')
    need(re.findall(r'\bASYNC enabled=.*', trace) == ['ASYNC enabled=1'], 'expected one ASYNC enabled=1')
    game = separate_pinned(game)
    for marker in ('CUBE_PINNED zero_weights=2304', 'FG_SCHEDULING async=1'):
        need([s for s in game.splitlines() if marker.split()[0] + ' ' in s] == [marker],
             'expected one ' + marker)
    need('CUBE_PASS frame=' not in game, 'unexpected profiling counters')
    # The worker emits ASYNC_DONE just before each sampled DONE. Keep ordering
    # and count malformed markers too, so no extra event can silently disappear.
    done = re.findall(r'\bDONE sequence=([0-9]+) ', trace)
    compute = re.findall(r'\bASYNC_DONE sequence=([0-9]+) type=2(?=\s|$)', trace)
    events = re.findall(r'\b(?:ASYNC_)?DONE\b', trace)
    need(done and done == compute and len(done) == len(set(done))
         and events == ['ASYNC_DONE', 'DONE'] * len(done),
         f'expected one ASYNC_DONE type=2 per DONE, got {compute} for {done}')
    return [int(n) for n in done]


def verify(run, live_start=False, diagnostics=False, dll=None, pinned=None):
    record = json.loads((run / 'check.json').read_text())
    need(record['environment'].get('METAL_FG401_ASYNC') == '1', 'missing async request')
    need(not live_start or record['live_start'], 'run did not use --live-start')
    need(not diagnostics or record['diagnostics'], 'run did not use --diagnostics')
    if dll:
        need(record['dxgi'] == app.sha(dll), 'wrong DXGI DLL')
    if pinned:
        need(record['tail']['game.dylib'] == app.sha(pinned), 'wrong pinned library')
    trace = (run / 'dxgi.log').read_text()
    result = dict(async_samples=samples(trace, (run / 'game.log').read_text(errors='replace')))
    smoke.verify(run, kcd=True, quality=True)
    if record['diagnostics']:
        import triplet
        info = triplet.verify(run / 'triplet')
        need(not info['all_black'] and not info['identical_rgb'], 'black or repeated triplet frame')
        meta = info['metadata']
        saved = (f"TRIPLET status=saved previous={meta['previous_id']} generated={meta['generated_id']} "
                 f"current={meta['current_id']} format={meta['format']}")
        need(re.findall(r'\bTRIPLET status=saved.*', trace) == [saved], 'wrong triplet in DXGI trace')
        result['triplet'] = info
    print(json.dumps(result, sort_keys=True))
    return result


def launch(run, dll, pinned, dry, live_start, diagnostics, archive=None):
    binary = dll.read_bytes()
    need((b'METAL_FG401_ASYNC' in binary or 'METAL_FG401_ASYNC'.encode('utf-16-le') in binary)
         and b'ASYNC_DONE sequence=' in binary and b'WF_CUBE_BLOCK' not in binary,
         'expected the async game DXGI build')
    data = pinned.read_bytes()
    need(b'CUBE_PINNED zero_weights=' in data and b'CUBE_PASS frame=' not in data,
         'expected the pinned library without counters')
    if diagnostics:
        import triplet  # Check NumPy availability before running the fixture.

    original = app.environment

    def environment(*args):
        env = original(*args)
        need(env['WINE_DXGI_PROXY_EXE'] == smoke.EXE, 'expected the Cube fixture')
        env['METAL_FG401_ASYNC'] = '1'
        return env

    with tempfile.TemporaryDirectory(dir=probe.OUT, prefix='async-cube-') as tmp:
        lib, hashes = cube.stage(Path(tmp), ('conv', 'round', 'late'))
        shutil.copyfile(pinned, lib)
        cache = lib.with_name('game-fast-v1.metalarc')
        if archive and archive.is_file():
            shutil.copyfile(archive, cache)
        elif live_start and not dry:
            cube.warm(lib)
        before = hashes('fast')
        with patch.object(app, 'TAIL', lib), patch.object(probe, 'tail_hashes', hashes), \
                patch.object(app, 'DXGI', dll), patch.object(app, 'environment', environment), \
                patch.object(smoke, 'LIVE_START', live_start), patch.object(smoke, 'DIAGNOSTICS', diagnostics):
            cfg = app.inputs()
            if not dry:
                run.mkdir()
                print(run, flush=True)
            smoke.run_smoke(run, cfg, dry, smoke.QUALITY_PROFILES)
            record = json.loads((run / 'check.json').read_text())
            need(record['environment']['METAL_FG401_ASYNC'] == '1', 'lost async request')
            need(before == hashes('fast') and record['tail'] == {**before, 'game.dylib': app.sha(pinned)},
                 'unexpected shader or library drift')
            if archive and not dry and not archive.exists():
                with cache.open('rb') as src, archive.open('xb') as out:
                    shutil.copyfileobj(src, out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--dll', type=Path)
    parser.add_argument('--pinned', type=Path)
    parser.add_argument('--archive', type=Path, help='reuse or export the private Wine Metal archive')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='stage and validate without starting Wine')
    modes.add_argument('--verify', action='store_true', help='read an existing smoke-runs directory')
    parser.add_argument('--live-start', action='store_true')
    parser.add_argument('--diagnostics', action='store_true', help='capture and check one triplet with NumPy')
    args = parser.parse_args(argv)
    if not args.verify and not (args.dll and args.pinned):
        parser.error('both --dll and --pinned are required to stage the fixture')
    run = app.run_dir(args.name, 'smoke-runs')
    dll = args.dll and args.dll.expanduser().resolve(strict=True)
    pinned = args.pinned and args.pinned.expanduser().resolve(strict=True)
    if args.dry_run:
        with tempfile.TemporaryDirectory(dir=app.BASE, prefix='dry-async-') as tmp:
            launch(Path(tmp), dll, pinned, True, args.live_start, args.diagnostics, args.archive)
        return
    if not args.verify:
        launch(run, dll, pinned, False, args.live_start, args.diagnostics, args.archive)
    verify(run, args.live_start, args.diagnostics, dll, pinned)


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, ValueError, ImportError, subprocess.SubprocessError) as error:
        sys.exit(f'async smoke: {error}')
