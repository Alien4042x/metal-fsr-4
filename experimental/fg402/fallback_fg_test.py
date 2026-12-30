#!/usr/bin/env python3
"""Inject a single recording failure into a private DXGI build and run hidden Cube."""
import argparse
from functools import partial
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
from unittest.mock import patch

import pack_release
import profile_fg_test as profile
from native_cube import need

cube = profile.cube
sys.path.insert(0, str(profile.ROOT / 'tools'))
import release

# These substitutions apply only to a temporary source tree. No fault
# switches are compiled into the shipping libraries.
ATTACH = 't.split->attachValidated(sdk,&discardable);'
FAULTS = {
    'prepare': ('record.trace.prepared=record.trace.count;', 'need(pre.frameID!=0,"injected-prepare");'),
    'ordinary': (ATTACH, 'need(s->early.recording,"injected-ordinary");'),
    'identity': (ATTACH, 'if(!s->early.recording)sdk=cmd;'),
    # The early test must fail before the irreversible SDK registration.
    'early': ('t.split->privateAllocator=allocator;', 'need(!s->early.recording,"injected-early");'),
}


def instrument(work, candidate, fault):
    src, out = work / 'source', work / 'instrumented'
    for name in ('src/bridge', 'src/dxgi', 'src/runtime', 'experimental/fg401', 'experimental/fg402'):
        shutil.copytree(profile.ROOT / name, src / name, symlinks=True)
    for name in ('src/vendor', 'src/shaders', 'experimental/fsr412'):
        (src / name).symlink_to(profile.ROOT / name)
    path = src / 'experimental/fg401/game/dispatch.hpp'
    need(path.resolve().is_relative_to(src) and not path.is_symlink(), 'expected private source')
    text = path.read_text()
    anchor, injection = FAULTS[fault]
    need(text.count(anchor) == 1, 'recording fixture changed')
    path.write_text(text.replace(anchor, injection + '\n        ' + anchor))
    out.mkdir()
    with patch.object(pack_release, 'ROOT', src):
        shaders = release.fg_shaders(release.sections(candidate / 'metal-fg.dylib'))
        _, proxy = pack_release.build_libraries(work, *shaders)
    shutil.copyfile(proxy, out / proxy.name)
    for name in (cube.LOADER, cube.FG, 'metal-fg.dylib', 'metal-fsr4.dylib', 'ntdll.dll'):
        shutil.copyfile(candidate / name, out / name)
    (out / 'fg-4.0.2').mkdir()
    for name in ('amdxc64.dll', cube.FG):
        shutil.copyfile(candidate / 'fg-4.0.2' / name, out / 'fg-4.0.2' / name)
    return out


def check(log, trace, frames, rows, *args, fault):
    n = profile.COUNT
    need(len(frames) == len(rows) == n and log.count(f'PASS direct_ffx_cube frames={n} ') == 1,
         'incomplete Cube output')
    need(all(int(r['backend']) == 4 and int(r['fsr4_dispatches']) == i and int(r['original_dispatches']) == 0
             for i, r in enumerate(frames, 1)), 'upscaler interrupted')
    need(all(int(r['game_ok']) == i and int(r['other_status']) == int(r['failures']) == 0
             for i, r in enumerate(rows, 1)), 'missed original or failed callback')
    need(rows[0]['dxgi_hr'] == '00000000' and all(r['dxgi_hr'] in ('', '00000000') for r in rows),
         'unexpected DXGI status')
    need(not re.search(r'FG_GAME_FATAL|QUARANTINE|ORPHAN_SPLIT|FAIL |DXGI_ERROR|ASYNC_FALLBACK|FG_NATIVE_FAILED',
                       log + trace), 'unrecovered failure')
    counts = [int(r['generated']) for r in rows]
    need(0 <= counts[-1] < n and counts == [min(i, counts[-1]) for i in range(1, n + 1)],
         'unexpected generation after rejection')
    need('FG_CONFIG frame=0 rc=0 enabled=1' in log and re.search(r'FG_CONFIG frame=\d+ rc=0 enabled=0', log),
         'missing SDK disable')
    if fault == 'prepare':
        need(counts[-1] == 0 and 'ERROR dispatch=injected-prepare' in trace and
             'FG_CONFIG frame=0 rc=0 enabled=0' in log, 'first Prepare was not disabled')
    else:
        early = fault == 'early'
        reason = 'SDK list identity' if fault == 'identity' else 'injected-' + fault
        need((counts[-1] > 0) == early and
             trace.count(f'FALLBACK generation={reason} early={int(early)} action=original') == 1,
             'missing recording rejection')
        need(f'FG_CALLBACK_DISPATCH frame={counts[-1]} rc=0 count=0' in log, 'bad skip count')
    return dict(injected=fault, originals=n, generated=counts[-1], failures=0, disabled=True)


def run(root, candidate, runtime, fault):
    src = instrument(root, candidate, fault)
    cfg = json.loads((profile.ROOT / '.local/fg401/inputs.json').read_text())
    dims = cube.sizes((1920, 1080), None)
    args = argparse.Namespace(standalone_316=None, candidate=src, omit_metal=False,
                              runtime=runtime, ntdll=None, direct=src / cube.FG, build_only=False)
    with patch.object(cube, 'EXE', profile.EXE), patch.object(cube, 'build', partial(profile.build, dimensions=dims)):
        libs = cube.stage(root, args, cfg)
    if (root / 'runtime/lib/d3dmetal').is_dir():
        cfg['d3dmetal'] = str(root / 'runtime/lib/d3dmetal')
    with patch.object(profile, 'check', partial(check, fault=fault)):
        profile.run(root, cfg, ['11'], dims, libs)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--candidate', type=Path, required=True)
    cli.add_argument('--runtime', type=Path, required=True)
    cli.add_argument('--fault', choices=FAULTS, required=True)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(dir=profile.BUILD, prefix='fallback-fg-') as name:
        run(Path(name), args.candidate, args.runtime, args.fault)
