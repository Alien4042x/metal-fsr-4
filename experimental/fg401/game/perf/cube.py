"""Stage an isolated copy of the exact fast graph. Never modify the game's Metal cache."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import overlap
import late
import convolution
import round176

app = overlap.app
probe = app.probe
SOURCE = probe.OUT / 'tail'


def warm(lib):
    """Prime only a staged copy and require 182 archive hits on re-open."""
    overlap.need(lib.parent.resolve()!=SOURCE.resolve(),'refusing to rebuild live cache')
    for i in range(2):
        test=subprocess.run([SOURCE/'game-preflight',lib,str(probe.TAIL_MODES.index('fast'))],
                            capture_output=True,text=True,timeout=100,check=True)
        overlap.need(test.stdout.count('TAIL_PIPELINE pso=')==182 and 'TAIL_READY' in test.stdout,
                     'incomplete Metal preflight')
        if i:
            overlap.need('FG401_ARCHIVE hits=182 misses=0 saved=0' in test.stderr,'archive misses after warmup')
    print('Metal archive verified: 182 hits',flush=True)


def stage(folder, selected):
    dest = folder / 'tail'
    dest.mkdir()
    files = [x for x in probe.tail_files('fast') if x.endswith('.metal')]
    ids = {int(Path(x).stem): x for x in files}
    overlap.need(len(files) == len(ids) == 182, 'unexpected fast graph')
    for name in [*files, 'game.dylib', 'game-fast-v1.metalarc']:
        p = dest / name
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, p)
    shaders={'conv':(154,convolution),'round':(176,round176),'late':(188,late)}
    expected=set()
    for label in selected:
        p,module=shaders[label]
        overlap.need(p not in expected,'duplicate shader selection')
        expected.add(p)
        module.generate((dest/ids[p]).parent)
    def hashes(kind):
        overlap.need(kind == 'fast', 'invalid graph')
        return {x: app.sha(dest / x) for x in files}
    baseline = probe.tail_hashes('fast')
    current = hashes('fast')
    changed = {i for i, x in ids.items() if current[x] != baseline[x]}
    overlap.need(changed == expected, 'wrong shader selection')
    print('Cube PSOs changed', sorted(changed), flush=True)
    return dest / 'game.dylib', hashes


def run(name, dll, count, selected, first, dry, counters=None, pinned=None):
    if first is not None:
        overlap.need(count < first < 2*count-1, 'capture needs two consecutive worker frames')
    with tempfile.TemporaryDirectory(dir=probe.OUT, prefix='perf-') as tmp:
        lib, hashes = stage(Path(tmp), selected)
        if counters:
            overlap.need(b'CUBE_PASS frame=' in counters.read_bytes(), 'wrong profiling library')
            shutil.copyfile(counters,lib)
        if pinned:
            overlap.need(not counters and b'CUBE_PASS frame=' not in pinned.read_bytes(), 'instrumented library')
            shutil.copyfile(pinned,lib)
        if 'conv' in selected:
            overlap.need(b'CUBE_PINNED zero_weights=' in lib.read_bytes(), 'missing weight check')
        before = hashes('fast')
        env = app.environment
        def configure(*args):
            data = env(*args)
            data['WF_CUBE_SNAPSHOT_AT'] = str(first or 0)
            return data
        with patch.object(app, 'TAIL', lib), patch.object(probe, 'tail_hashes', hashes), \
                patch.object(app, 'environment', configure):
            overlap.launch(name, dll, count, True, dry, True, first is not None)
            overlap.need(before == hashes('fast'), 'shader drift')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--dll', type=Path, required=True)
    cli.add_argument('--count', type=int, required=True)
    cli.add_argument('--shaders', nargs='*', choices=['late', 'conv', 'round'], default=[])
    cli.add_argument('--first', type=int)
    cli.add_argument('--counters', type=Path)
    cli.add_argument('--pinned', type=Path)
    cli.add_argument('--dry-run', action='store_true')
    args = cli.parse_args()
    run(args.name, args.dll, args.count, args.shaders, args.first, args.dry_run, args.counters, args.pinned)
