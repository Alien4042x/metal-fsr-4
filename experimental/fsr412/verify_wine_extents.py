"""Verify Lite from a Windows FFX client using a private Wine + D3DMetal copy.

python3 experimental/fsr412/verify_wine_extents.py --runtime ../../build/metal-fsr4/terminal \
    --zip release/metal-fsr4-macos-arm64.zip
Use --library /path/to/embedded.dylib instead to build the PE from this checkout.
"""
import argparse
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from zipfile import ZipFile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SDK = ROOT / 'src/vendor/fsr-sdk'
LOADER = 'amd_fidelityfx_loader_dx12.dll'
UPSCALER = 'amd_fidelityfx_upscaler_dx12.dll'
LIBRARY = 'lib/metal-fsr4.dylib'
ARCHES = ('x86_64-windows', 'aarch64-windows')
READY = 'DLL_NATIVE_READY own_transport=1 scene_callback=0 model=4.1.2 lazy=1 verified=1'


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def image_id(path):
    data = path.read_bytes()
    offset, = struct.unpack_from('<I', data, 60)
    need(data[offset:offset+4] == b'PE\0\0', f'Invalid PE {path}')
    return struct.unpack_from('<I', data, offset+8)[0], struct.unpack_from('<I', data, offset+80)[0]


def verify(log, images, w, h, dynamic, inputs, inverted=True, exposure_drs=False):
    lines = log.splitlines()
    need('FAIL' not in log and 'DEGRADED' not in log, 'Wine client or transport failed')
    need([line for line in lines if line.startswith('DEPTH ')] == [f'DEPTH inverted={int(inverted)}'],
         'unexpected depth mode')
    expected = [f'IMAGE {name} {stamp} {size}' for name, (stamp, size) in images.items()]
    expected += [f'CREATE rc=0 output={w}x{h} dynamic={int(dynamic)}', READY]
    samples, mixed, peaks, resets = [], [], [], []
    for i, (rw, rh) in enumerate(inputs, 1):
        expected += [f'DLL_NATIVE_FRAME frame={i}', f'OUTPUT frame={i} input={rw}x{rh} invalid=0']
    expected.append('PASS lite_wine_extents')
    seen = []
    for line in lines:
        if line.startswith('DLL_NATIVE_FRAME'):
            match = re.fullmatch(r'(DLL_NATIVE_FRAME frame=\d+) gpu_ms=(\d+\.\d+)', line)
            need(match and float(match[2]) > 0, f'Invalid GPU timing {line}')
            samples.append(float(match[2]))
            seen.append(match[1])
        elif line.startswith('OUTPUT '):
            match = re.fullmatch(r'(OUTPUT frame=(\d+) input=\d+x\d+ invalid=0) mixed=(\d+) peak=(\d+)', line)
            need(match, f'Invalid pixels or missing readback {line}')
            # At the return to 50% the temporal filter can mix a few pixels
            # across R=0.5. Measured 1 at 1080p and 4 at 2160p. The identical
            # input after resetting history must have none. Observed peak
            # 0.5181, so bound the FP16 excursion to 1/32 above the midpoint.
            # The exposure replay has this same high-to-low transition on
            # frames 2 and 4 (one pixel at 0.5142 for each 1080p readback).
            transitions = (2, 4) if exposure_drs else (4,)
            limit = (w*h)//(1920*1080) if dynamic and int(match[2]) in transitions else 0
            count, peak = int(match[3]), int(match[4])
            need(count <= limit and (0x3800 <= peak <= 0x3840 if count else peak == 0), f'Stale pixels {line}')
            mixed.append(count)
            peaks.append(struct.unpack('<e', struct.pack('<H', peak))[0] if count else None)
            seen.append(match[1])
        elif line.startswith('KCD_LITE '):
            # The packaged library reports its first two frames and every reset.
            fields = dict(item.split('=', 1) for item in line.split()[1:])
            need({'frame','render','display','reset','sharpen'} <= fields.keys(), 'missing Lite telemetry')
            resets.append((int(fields['frame']), fields['render'], fields['display'],
                           int(fields['reset']), int(fields['sharpen'])))
        elif line.startswith(('IMAGE ', 'CREATE ', 'DLL_NATIVE_READY', 'PASS ')):
            seen.append(line)
    need(seen == expected, f'Unexpected Wine results {seen}, expected {expected}')
    reset_ids = (1, 3, 5, 7) if exposure_drs else (1, 5)
    sharpen_ids = (2,) if exposure_drs else (2, 5)
    need(resets == [(i, f'{rw}x{rh}', f'{w}x{h}', int(i in reset_ids), int(i in sharpen_ids))
                    for i, (rw, rh) in enumerate(inputs, 1) if i == 2 or i in reset_ids],
         f'Unexpected Lite history {resets}')
    return dict(output=[w, h], dynamic=dynamic, inverted=inverted, inputs=inputs, verified_gpu_ms=samples,
                checked_pixels=w*h*len(inputs), invalid_pixels=0, mixed_pixels=mixed, peak_mixed_red=peaks,
                reset_frames=[frame for frame, _, _, reset, _ in resets if reset])


def verify_exposure(log, images, inputs):
    report = verify(log, images, 1920, 1080, True, inputs, exposure_drs=True)
    pairs = [(.25,1), (4,1), (.5,2), (2,.5), (.75,2), (.75,.5), (.5,1), (2,1)]
    rows = [line for line in log.splitlines() if line.startswith('GAIN ')]
    need(len(rows) == len(pairs) == len(inputs) and inputs == inputs[:2]*4 and inputs[0] != inputs[1],
         'expected four replays of two distinct viewports')
    differences = []
    for i, ((exposure, pre), row) in enumerate(zip(pairs, rows), 1):
        prefix = f'GAIN frame={i} exposure={exposure:.2f} pre={pre:.2f} changed='
        need(row.startswith(prefix) and row[len(prefix):].isdigit(), f'Unexpected exposure {row}')
        changed = int(row[len(prefix):])
        need((changed == 0 if i <= 4 else 1920*1080//100 < changed <= 1920*1080),
             f'Unexpected RGB comparison {row}')
        differences.append(changed)
    samples = [dict(item.split('=', 1) for item in line.split()[1:])
               for line in log.splitlines() if line.startswith('KCD_LITE ')]
    need(all(float(sample['exposure']) == pairs[int(sample['frame']) - 1][0] for sample in samples),
         'unexpected exposure received by Metal')
    report.update(exposure_pre_exposure=pairs, changed_rgb_pixels=differences)
    return report


def verify_recovery(log):
    need(log.count('FAIL native full frame exposure input') == 1 and
         log.count('pending=0 recovery=nearest next=original detail=exposure input') == 1 and
         log.count('RECOVERY provider=original') == 1 and log.count('DLL_NATIVE_FRAME frame=') == 1 and
         log.count('PASS lite_wine_extents') == 1 and 'DEGRADED' not in log, 'incomplete recovery')
    rows = re.findall(r'^OUTPUT frame=(\d+) input=960x540 invalid=0 mixed=0 peak=0$', log, re.M)
    need(rows == ['1','2','3'], 'invalid recovery output')
    return dict(output=[1920,1080], frames=['Lite','current color','original'], invalid_pixels=0)


def verify_queue_failure(log, signal, repeated=False):
    failures = ['FAIL BRIDGE_SUBMIT continuation sent, next=original']
    if repeated:
        failures.insert(0, 'FAIL BRIDGE_HRESULT reason=bridge upstream signal hr=0x80004005')
    need(signal in (1, 2) and [line for line in log.splitlines() if 'FAIL' in line] == failures
         and 'DEGRADED' not in log, 'queue recovery failed')
    expected = [READY, 'DLL_NATIVE_FRAME frame=1']
    if signal == 2:
        expected.append('DLL_NATIVE_FRAME frame=2')
    expected.append(f'INJECT signal={signal}')
    if signal == 1:
        expected.append('INJECT signal=1' if repeated else 'DLL_NATIVE_FRAME frame=2')
    expected.append('RECOVERY provider=original')
    if signal == 2:
        expected.append('BRIDGE_DEFERRED_RELEASE waiting for queue completion')
    expected.append('RESTART same_device=1')
    if signal == 2:
        expected += ['INJECT signal=2', 'RESTART frame=4 provider=original',
                     'BRIDGE_RECLAIM completed=2', READY, 'RESTART frame=5 provider=Lite',
                     'DLL_NATIVE_FRAME frame=1']
    else:
        expected += [READY, 'RESTART frame=4 provider=Lite', 'DLL_NATIVE_FRAME frame=1',
                     'RESTART frame=5 provider=Lite', 'DLL_NATIVE_FRAME frame=2']
    expected.append('PASS lite_wine_extents')
    events = []
    for line in log.splitlines():
        if line.startswith('DLL_NATIVE_FRAME'):
            match = re.fullmatch(r'(DLL_NATIVE_FRAME frame=\d+) gpu_ms=(\d+\.\d+)', line)
            need(match and float(match[2]) > 0, f'Invalid GPU timing {line}')
            events.append(match[1])
        elif line.startswith(('DLL_NATIVE_READY', 'INJECT', 'RECOVERY', 'BRIDGE_DEFERRED_RELEASE',
                              'BRIDGE_RECLAIM', 'RESTART', 'PASS')):
            events.append(line)
    need(events == expected, f'Unexpected recovery sequence {events}, expected {expected}')
    rows = re.findall(r'^OUTPUT frame=(\d+) input=960x540 invalid=0 mixed=(\d+) peak=\d+$', log, re.M)
    mixed = 1920*1080 if repeated else 0
    need(log.count('OUTPUT frame=') == 5 and
         rows == [('1','0'),('2',str(mixed)),('3','0'),('4','0'),('5','0')],
         'continuation, fallback or restart failed')
    return dict(signal=signal, repeated_input_failure=repeated, continuation=True, stale_frames=int(repeated),
                deferred_release=signal == 2, next_provider='original', restarted_on_same_device=True,
                restarted_providers=['original' if signal == 2 else 'Lite', 'Lite'])


def prepare(work, args):
    game = work / 'game'
    game.mkdir()
    exe = game / 'lite-extents.exe'
    cxx = os.environ.get('MINGW_CXX', Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++')
    subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-static',
                    '-DWF_FSR_SDK_240', '-DWF_FSR412_LITE', '-I', SDK, '-I', ROOT / 'src/runtime',
                    HERE / 'verify_wine_extents.cpp', '-o', exe, '-ld3d12', '-ldxgi', '-ldxguid'], check=True)
    runtime = work / 'runtime'
    subprocess.run(['/bin/cp', '-cR', args.runtime.resolve(strict=True), runtime], check=True)
    loader = work / LOADER
    library = work / 'lite.dylib'
    if args.zip or args.package:
        with (ZipFile(args.zip) if args.zip else nullcontext(args.package)) as package:
            def raw(name):
                return package.read(name) if args.zip else (package / name).read_bytes()

            manifest = json.loads(raw('manifest.json'))['files']

            def read(name):
                data = raw(name)
                need(hashlib.sha256(data).hexdigest() == manifest[name], f'Wrong package digest {name}')
                return data

            loaders = {read(f'lib/wine/{arch}/{name}') for arch in ARCHES for name in (LOADER, UPSCALER)}
            need(len(loaders) == 1, 'Expected one identical Lite loader for both architectures and aliases')
            loader.write_bytes(loaders.pop())
            library.write_bytes(read(LIBRARY))
    else:
        from build_cube import build_loader
        shutil.copyfile(args.library, library)
        build_loader(work, sdk240=SDK, packed_input=True, winebuild=runtime / 'bin/winebuild')
    # Replace private copies only, before wineboot can populate system32.
    for rel, source in [(LIBRARY, library)] + [
            (f'lib/wine/{arch}/{name}', loader) for arch in ARCHES for name in (LOADER, UPSCALER)]:
        target = runtime / rel
        need(target.parent.resolve().is_relative_to(runtime) and not target.is_symlink(),
             'Expected private Wine target')
        target.unlink(missing_ok=True)
        shutil.copyfile(source, target)
    for name in (LOADER, UPSCALER):
        shutil.copyfile(SDK / 'signedbin' / name, game / name)
    shutil.copyfile(game / LOADER, game / 'original-loader.dll')
    return exe, runtime, loader, library


def win(path):
    return 'Z:' + str(path).replace('/', '\\')


def run(work, args):
    exe, runtime, loader, library = prepare(work, args)
    backend = runtime / 'lib/d3dmetal'
    images = dict(d3d12=image_id(backend / 'wine/aarch64-windows/d3d12.dll'), loader=image_id(loader))
    report = dict(sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (loader, library)},
                  cases=[])
    wine = runtime / 'bin/wine'
    server = runtime / 'bin/wineserver'
    prefix = work / 'prefix'
    need(not prefix.exists() and not prefix.is_symlink(), 'Fresh prefix required')
    env = {k: os.environ[k] for k in ('USER', 'LOGNAME', 'PATH', 'LANG') if k in os.environ}
    env.update(HOME=str(work), TMPDIR=str(work), WINEPREFIX=str(prefix), WINEUSYNC='1',
               WINE_X64_TRANSLATOR='apple', WINEDEBUG='-all,err+all',
               GRAPHICS_BACKEND='d3dmetal', D3DMETAL_RUNTIME_DIR=str(backend), CROSSARCH_RUNTIME_DIR=str(backend),
               WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=')

    def invoke(command):
        with (work / 'stdout').open('wb') as out, (work / 'stderr').open('wb') as err:
            result = subprocess.run([wine, *command], cwd=exe.parent, env=env, stdin=subprocess.DEVNULL,
                                    stdout=out, stderr=err, timeout=90)
        need(result.returncode == 0, f'Wine failed with exit code {result.returncode}')
        return (work / 'stdout').read_text(errors='replace') + '\n' + (work / 'stderr').read_text(errors='replace')

    try:
        invoke(['wineboot.exe', '-i'])
        if not args.height or 1080 in args.height:
            env.update(Enabled_Metal_FSR4='1', Enabled_Metal_FG='0')
            inputs = [(960,540)]*2
            log = invoke([exe, '1920', '1080', '7', '960', '540'] + ['960','540']*2)
            need(log.count('AUTOMATIC no_version_override') == 1, 'automatic selection missing')
            report['automatic'] = verify(log, images, 1920, 1080, False, inputs, True)
            for name in (LOADER, UPSCALER):
                need((exe.parent/name).read_bytes() == (SDK/'signedbin'/name).read_bytes(),
                     'Game provider changed')
        env.update(Enabled_Metal_FSR4='1', Enabled_Metal_FG='0',
                   METAL_FSR4_ORIGINAL_LOADER=win(exe.parent / 'original-loader.dll'),
                   METAL_FSR4_LIBRARY='\\??\\' + win(runtime / LIBRARY))
        env['WINEDLLOVERRIDES'] += ';amd_fidelityfx_loader_dx12=b;amd_fidelityfx_upscaler_dx12=n'
        for h in args.height or (1080, 2160):
            w = h * 16 // 9
            perf = w//2, h//2
            for dynamic, inverted in ((True, True), (False, True), (True, False)):
                inputs = ([perf, (round(w*.437), round(h*.437)), (round(w*.631), round(h*.631)), perf, perf]
                          if dynamic else [perf, perf])
                rw, rh = max(inputs)
                values = [w, h, int(dynamic) if inverted else 3, rw, rh, *(v for size in inputs for v in size)]
                log = invoke([exe, *map(str, values)])
                need(log.count('QUERIES versions=3 resolution=6') == 1, 'incomplete provider queries')
                report['queries'] = dict(version_cases=3, resolution_cases=6)
                report['cases'].append(verify(log, images, w, h, dynamic, inputs, inverted))
        if not args.height or 1080 in args.height:
            log = invoke([exe, '1920', '1080', '2', '960', '540'] + ['960','540']*3)
            report['recovery'] = verify_recovery(log)
            log = invoke([exe, '1920', '1080', '4', '1920', '1080', '1920', '1080'])
            need(log.count('NATIVE_AA provider=original') == 1 and 'DLL_NATIVE_FRAME' not in log and
                 log.count('OUTPUT frame=1 input=1920x1080 invalid=0 mixed=0 peak=0') == 1 and
                 log.count('PASS lite_wine_extents') == 1 and 'FAIL' not in log, 'Native AA failed')
            report['native_aa'] = dict(output=[1920,1080], provider='original', invalid_pixels=0)
            report['queue_failures'] = []
            for mode, signal in ((5, 1), (6, 2), (9, 1)):
                log = invoke([exe, '1920', '1080', str(mode), '960', '540'] + ['960','540']*3)
                report['queue_failures'].append(verify_queue_failure(log, signal, repeated=mode == 9))
            inputs = [(960,540), (839,472)]*4
            log = invoke([exe, '1920', '1080', '8', '960', '540'] +
                         [str(v) for size in inputs for v in size])
            report['exposure_drs'] = verify_exposure(log, images, inputs)
    except Exception:
        for name in ('stdout', 'stderr'):
            path = work / name
            if path.exists():
                print('\n'.join(line for line in path.read_text(errors='replace').splitlines()
                               if not line.startswith(('CONTINUATION_API', 'BRIDGE ')))[-2000:], file=sys.stderr)
        raise
    finally:
        if prefix.is_dir():
            subprocess.run([server, '-k'], env=env, timeout=20)
            subprocess.run([server, '-w'], env=env, check=True, timeout=30)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True, help='Standalone development Wine with lib/d3dmetal')
    parser.add_argument('--height', type=int, choices=(1080, 2160), action='append', help='Default: both')
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--zip', type=Path)
    source.add_argument('--package', type=Path, help='Unpacked combined package with manifest.json')
    source.add_argument('--library', type=Path)
    with tempfile.TemporaryDirectory(prefix='lite-wine-') as name:
        print(json.dumps(run(Path(name).resolve(), parser.parse_args()), indent=2))
