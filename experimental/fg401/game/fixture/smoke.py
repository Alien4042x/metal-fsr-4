#!/usr/bin/env python3
"""Exercise the KCD2 DXGI route with a steady or changing render resolution."""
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
import launch as app

need = app.need
EXE = 'profile-cube.exe'
COUNT = 46
LIVE_START = False
WIN11_CUBE = False
SDK240 = None
ML_VERSION = '4.0.1'
DIAGNOSTICS = False
FIXTURE = Path(__file__).resolve().parent
LIMIT = 240
BALANCED = ('balanced', 2024, 847)
KCD_PROFILES = (('performance', 1720, 720), ('ultraperf', 1146, 480), BALANCED)
QUALITY_PROFILES = KCD_PROFILES + (('quality', 2293, 960), KCD_PROFILES[0])


def select_profiles(kcd, quality):
    need(not quality or kcd, '--quality requires --kcd-inputs')
    return QUALITY_PROFILES if quality else KCD_PROFILES if kcd else (BALANCED,)


def kcd_source(source, profiles):
    # 3440 / 3 rounds to 1147 in the usual probe. Use the actual KCD dimensions.
    start = source.index('struct RenderProfile {')
    end = source.index('static void check(', start)
    entries = ','.join(f'{{"{name}",{w},{h}}}' for name, w, h in profiles)
    source = source[:start] + '''
struct RenderProfile { const char *name; UINT w,h; };
static constexpr RenderProfile Profiles[]={''' + entries + '''};
static unsigned FramesPerProfile=6;
static constexpr unsigned ProfileCount=sizeof(Profiles)/sizeof(*Profiles);
static void selectProfile(unsigned phase){
 RW=Profiles[phase].w; RH=Profiles[phase].h;
}
''' + source[end:]
    include = '#include "scene_ffx_gamepath_provider.hpp"'
    provider = (app.PROJECT / 'experimental/cube/scene_ffx_gamepath_provider.hpp').read_text()
    old = 'x.cameraNear=.1f;x.cameraFar=100;x.cameraFovAngleVertical=2*atanf(1/1.8f);x.viewSpaceToMetersFactor=1;'
    need(source.count(include) == provider.count(old) == 1, 'unexpected scene camera source')
    camera = r'''
  x.cameraNear=.05f;x.cameraFar=8000.f;x.cameraFovAngleVertical=.857033f;x.viewSpaceToMetersFactor=0.f;
  // Keep the entire camera line in one write during concurrent FG startup.
  char cameraLine[256]; DWORD wrote=0;
  const int bytes=snprintf(cameraLine,sizeof(cameraLine),"KCD_INPUTS frame=%u render=%ux%u near=%g far=%g fov=%g scale=%g\n",frames,
    x.renderSize.width,x.renderSize.height,x.cameraNear,x.cameraFar,x.cameraFovAngleVertical,x.viewSpaceToMetersFactor);
  fflush(stdout);
  if(bytes<=0||size_t(bytes)>=sizeof(cameraLine)||
     !WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),cameraLine,DWORD(bytes),&wrote,nullptr)||wrote!=DWORD(bytes)) abort();
  '''
    return source.replace(include, provider.removeprefix('#pragma once\n').replace(old, camera))


def build_scene(output, profiles):
    # Cold pipeline creation took 61.4 seconds in the first test. The original
    # 60-second budget included the entire first frame and stopped before #2.
    source = app.probe.checked(app.PROJECT / 'experimental/cube/scene.cpp',
        'f017ea1700b0ef83163bdb74084e7d3072c52e7a92e958f13952e9a58df36b5e').read_text()
    old = 'option("WF_CUBE_SECONDS",20,1,60)'
    need(source.count(old) == 1, 'unexpected scene time limit')
    source = source.replace(old, f'option("WF_CUBE_SECONDS",20,1,{LIMIT})')
    if profiles != (BALANCED,):
        source = kcd_source(source, profiles)
    cxx = os.environ.get('MINGW_CXX', str(Path.home() / 'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    subprocess.run([cxx, '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-static', '-municode',
                    *(['-DWF_FSR_SDK_240','-DWF_FG402_CUBE','-I',SDK240] if SDK240 else []),
                    '-DWF_CUBE_CADENCE', '-I', app.PROJECT / 'src/runtime',
                    '-I', app.PROJECT / 'experimental/cube', '-x', 'c++', '-', '-o', output,
                    '-ld3d12', '-ldxgi', '-ldxguid', '-ld3dcompiler', '-lpsapi'],
                   input=source.encode(), check=True)


def prepare(run, cfg, profiles):
    app.stage(run, cfg)
    binary = (run / 'dxgi.dll').read_bytes()
    for symbol in (b'WfFgProbeGenerated', b'WfFgProbeDrain', b'WfFgProbeHudlessCounts'):
        need(symbol in binary, f'missing DXGI probe export {symbol}')
    fx = run / 'fixture'
    fx.mkdir()
    source = Path(json.loads((app.probe.OUT / 'inputs.json').read_text())['scene']).resolve(strict=True)
    for name in (app.probe.LOADER, 'amd_fidelityfx_upscaler_dx12.dll',
                 'dxcompiler.dll', 'dxil.dll', 'scene_ffx_gamepath.hlsl'):
        shutil.copyfile(source / name, fx / name)
    build_scene(fx / EXE, profiles)
    _, width, height = profiles[0]
    prefix = run / 'prefix'
    need(not prefix.exists() and not prefix.is_symlink(), 'fresh prefix required')
    env = app.environment(run, cfg, prefix, EXE)
    if LIVE_START:
        env.pop('METAL_FG401_WAIT_READY', None)
    if DIAGNOSTICS:
        folder=run/'triplet'
        folder.mkdir()
        (folder/'capture.trigger').touch(exist_ok=False)
        env.update(METAL_FG401_CAMERA_PROBE='1', METAL_FG401_TRIPLET_DIR=app.win(folder))
    env['WINEDLLOVERRIDES'] = 'mscoree,mshtml,winedbg.exe,winemenubuilder.exe=;' + env['WINEDLLOVERRIDES']
    env.update(WF_CUBE_PROVIDER='fsr4', WF_CUBE_HUDLESS_TEST='1', WF_CUBE_EXTERNAL_FG='1',
               WF_CUBE_PROFILE_PROBE='1', WF_CUBE_HUD_BOUNDARY_PROBE='separate-list',
               WF_CUBE_WIDTH='3440', WF_CUBE_HEIGHT='1440', WF_CUBE_RENDER_WIDTH=str(width),
               WF_CUBE_RENDER_HEIGHT=str(height), WF_CUBE_SECONDS=str(LIMIT), WF_CUBE_VISIBLE='0',
               WF_CUBE_FRAMES=str(COUNT * len(profiles)), CADENCE_SAMPLES=str(COUNT), FSR_LAB_OUTPUT_DIR=app.win(run))
    return fx, prefix, env


def validate(run, cfg, fx, env, profiles):
    wrapped = app.wrapped(run, cfg, env, fx)
    need(wrapped['WINEPREFIX'] == str(run / 'prefix') and
         wrapped['WINE_DXGI_PROXY_EXE'] == EXE and wrapped['METAL_FSR4_ORIGINAL_FG'] == app.win(app.FG),
         'wrong cube routing')
    record = app.manifest(run, cfg, wrapped)
    record.update(scene=app.sha(fx / EXE), frames=int(env['WF_CUBE_FRAMES']), scene_limit=LIMIT,
                  visible=env['WF_CUBE_VISIBLE']=='1',
                  kcd_inputs=profiles != (BALANCED,), quality=profiles == QUALITY_PROFILES,
                  profiles=profiles, dxgi_source=str(app.DXGI), live_start=LIVE_START, diagnostics=DIAGNOSTICS)
    (run / 'check.json').write_text(json.dumps(record, indent=2) + '\n')
    return wrapped


def run_smoke(run, cfg, dry, profiles):
    fx, prefix, env = prepare(run, cfg, profiles)
    if dry:
        # Simulate the single drive mapping checked by fsr4-env. This is a
        # fresh disposable directory, not a Wine-created or user prefix.
        (prefix / 'dosdevices').mkdir(parents=True)
        (prefix / 'dosdevices/z:').symlink_to('/')
        validate(run, cfg, fx, env, profiles)
        sizes = ', '.join(f'{w}x{h}' for _, w, h in profiles)
        visibility='visible' if env['WF_CUBE_VISIBLE']=='1' else 'hidden'
        print(f"Dry run: {EXE} frames={env['WF_CUBE_FRAMES']} {visibility}, {LIMIT}s, {sizes} -> 3440x1440. No Wine started.")
        return
    wine, server = (cfg['runtime'] / 'bin' / name for name in ('wine', 'wineserver'))
    need(env['WINEPREFIX'] == str(prefix) and prefix.parent == run and not prefix.exists(), 'invalid prefix')

    def execute(args, log, variables, timeout):
        with (run / log).open('xb') as output:
            subprocess.run([wine, *args], env=variables, cwd=fx, check=True, timeout=timeout,
                           stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)

    try:
        execute(['wineboot.exe', '-i'], 'boot.log', env, 45)
        if WIN11_CUBE:
            execute(['reg.exe','add',r'HKCU\Software\Wine\AppDefaults'+chr(92)+EXE,
                     '/v','Version','/d','win11','/f'], 'version.log',env,30)
        execute([fx / EXE], 'game.log', validate(run, cfg, fx, env, profiles), LIMIT + 60)
    finally:
        if prefix.is_dir() and not prefix.is_symlink():
            subprocess.run([server, '-k'], env=env, timeout=15, check=False)
            subprocess.run([server, '-w'], env=env, timeout=30, check=True)
            shutil.rmtree(prefix)


def rows(path, total):
    with path.open(newline='') as f:
        data = list(csv.DictReader(f))
    need(len(data) == total and all(None not in x and None not in x.values() for x in data),
         f'incomplete {path.name} ({len(data)} rows, expected {total})')
    return data


def reference316(record, game):
    need(record['environment']['METAL_FG401_GAME']=='0' and not record.get('live_start')
         and not record.get('diagnostics') and record['profiles']==[list(KCD_PROFILES[0])],
         'expected fixed Performance 3.1.6 reference')
    for line in ('FG_GAME_SWAPCHAIN attached=1 output=3440x1440', 'FG_SCHEDULING async=1',
                 'FG_INITIAL_PROVIDER active=f600000000c01006 legacy=f600000000c01006'):
        need([s for s in game.splitlines() if s.startswith(line.split()[0]+' ')]==[line],
             'wrong 3.1.6 reference marker '+line)
    need(game.count('provider=3.1.6 generation=amd input=legacy_no_world_camera')==1
         and 'FG401_VERIFIED' not in game and 'FG401_ARCHIVE' not in game
         and 'FG_GAME_FATAL' not in game, 'unexpected FG provider in reference')


def verify(run, kcd=False, quality=False, *, fg316=False):
    record = json.loads((run / 'check.json').read_text())
    need(not kcd or record.get('kcd_inputs'), 'run was not prepared with --kcd-inputs')
    need(not quality or record.get('quality'), 'run was not prepared with --quality')
    kcd = record.get('kcd_inputs', False)
    profiles = select_profiles(kcd, record.get('quality', False))
    if kcd or 'profiles' in record:
        need(record['profiles'] == [list(p) for p in profiles], 'unexpected profile sequence')
    total = COUNT * len(profiles)
    need(record['frames'] == total, 'wrong recorded frame count')
    game = (run / 'game.log').read_text(errors='replace')
    if fg316:
        reference316(record, game)
    trace = (run / 'dxgi.log').read_text(errors='replace') if not fg316 or (run / 'dxgi.log').exists() else ''
    need(' ERROR ' not in trace and 'FG_GAME_FALLBACK' not in game and 'FAIL direct_ffx_cube' not in game,
         'runtime failure, inspect dxgi.log and game.log')
    skipped=0
    if not fg316:
        camera=record.get('environment',{}).get('METAL_FG401_CAMERA','static-test')
        need(camera in ('static-test','kcd2'), 'unrecognized camera mode')
        if camera=='kcd2':
            need('camera=static-test' not in trace and 'CAMERA_PAYLOAD id=0 ' in trace
                 and any(f'PREPARE id=0 camera={source} hudless=1' in trace for source in ('kcd2', 'live'))
                 and 'CAMERA_MISS ' not in trace,
                 'current frame camera did not reach FG')
        need(ML_VERSION in ('4.0.1','4.0.2'), 'unrecognized provider target')
        expected_id='f600000001000002' if ML_VERSION=='4.0.2' else 'f600000081000001'
        if ML_VERSION=='4.0.2':
            need('FG402_VERIFIED id='+expected_id+' name=4.0.2' in game
                 and 'FG401_VERIFIED' not in game, 'wrong active SDK provider')
        for marker in ('SWAP_READY sdk=1 queue=1', f'display=3440x1440 render={profiles[0][1]}x{profiles[0][2]}',
                       'camera='+camera, f'CONTEXT version={ML_VERSION} id={expected_id}',
                       'shaders=78', 'mode=fast', 'hudless=1'):
            need(marker in trace, 'missing DXGI evidence ' + marker)
        if record.get('live_start'):
            m=re.findall(r'CONTEXT .*? skipped=(\d+)',trace)
            need(len(m)==1 and 'test_wait=0' in trace and 'WARM_READY' in trace, 'missing startup evidence')
            skipped=int(m[0])
            need(0<=skipped<total-5 and (skipped==0 or 'WARM_PENDING action=present_original' in trace),
                 'incomplete async handoff')
        if record.get('diagnostics'):
            need('CAMERA installed=1' in trace and 'CAMERA frame=' in trace and 'TRIPLET status=saved' in trace,
                 'missing camera observer or triplet')
        done = re.findall(r' DONE sequence=(\d+) frame=(\d+) metal=182 dx12=9 shared=1 ', trace)
        samples = [*range(1, 6), *range(60, total-skipped+1, 60)]
        need(done == [(str(n), str(n-1)) for n in samples], f'incomplete fast graph samples {done}')
    for marker in ('FG_QUEUE_OBSERVER owner=dxgi mode=amd', 'FG_QUEUE_OBSERVER bound=metal_fsr4',
                   'HUD_BOUNDARY_PROBE_BEGIN layout=separate-list explicit=0',
                   'BACKEND_START hr=00000000 count=0', f'PASS direct_ffx_cube frames={total} captures=0 ',
                   f'contexts_created={len(profiles)} contexts_destroyed={len(profiles)} '):
        need(marker in game, 'missing scene evidence ' + marker)
    last = -1
    for phase, (name, width, height) in enumerate(profiles):
        complete = (phase+1)*COUNT
        begin = f'PROFILE_PROBE_BEGIN phase={phase} name={name} frame={phase*COUNT}\n'
        end = f'PROFILE_PROBE_END phase={phase} name={name} frames={COUNT}\n'
        need(game.count(begin) == game.count(end) == 1 and last < game.index(begin) < game.index(end),
             f'incomplete profile {phase} ({name})')
        last = game.index(end)
        segment = game[game.index(begin):last]
        produced=max(0,complete-skipped)
        need(f'BACKEND_DRAIN phase={phase} hr=00000000 count={complete+produced} stats_hr=00000000 stats_count={complete+produced} ' in segment
             and f'HUD_BOUNDARY_PROBE_STATS captured={produced} missing=0 generated={produced}\n' in segment,
             f'incomplete presentation or capture in {name}')
        if kcd:
            camera = 'near=0.05 far=8000 fov=0.857033 scale=0'
            received = f' INPUT calls={phase*COUNT+1} display=3440x1440 render={width}x{height} flags=8 {camera}\n'
            if not fg316:
                need(trace.count(received) == 1, f'wrong DXGI input at start of {name}')
            actual = [line for line in segment.splitlines() if line.startswith('KCD_INPUTS ')]
            expected = [f'KCD_INPUTS frame={i} render={width}x{height} {camera}'
                        for i in range(COUNT)]
            need(actual == expected, f'wrong projection or render size in {name}')
    for i, frame in enumerate(rows(run / 'frames.csv', total)):
        phase, local = divmod(i, COUNT)
        need((int(frame['frame']), int(frame['backend']), int(frame['fsr4_dispatches']),
              int(frame['original_dispatches']), int(frame['outstanding'])) == (i, 4, local+1, 0, 0),
             f'FSR4 bypass or backlog at frame {i}')
        need((int(frame['reset']), int(frame['context_creates']), int(frame['context_destroys']),
              int(frame['generated_callbacks'])) == (int(local == 0), phase+1, phase, max(0,i+1-skipped)),
             f'wrong context transition or FG callbacks at frame {i}')
    provider='amd316' if fg316 else 'amd'+ML_VERSION.replace('.','')
    previous = -1
    for i, row in enumerate(rows(run / 'cadence.csv', total)):
        _, width, height = profiles[i // COUNT]
        need(row['mode'] == ('idle' if i<skipped else provider) and
             [int(row[k]) for k in ('width', 'height', 'render_width', 'render_height')] == [3440, 1440, width, height],
             f'wrong provider or resolution at frame {i}')
        need(int(row['game_ok']) == i+1 and all(int(row[key]) == max(0,i+1-skipped) for key in ('captured', 'queue_copies')) and
             all(int(row[key]) == 0 for key in ('other_status', 'failures', 'missing')) and
             int(row['generated']) == max(0,i+1-skipped) and int(row['time_us']) > previous,
             f'capture, generation or timing mismatch at frame {i}')
        previous = int(row['time_us'])
    label='3.1.6' if fg316 else ML_VERSION+' fast'
    print(f'Verified FG {label}, {len(profiles)} profile(s), {total} inputs, {2*total-skipped} DXGI presents, {skipped} during warmup. '
          f'Apple HUD log records: {game.count("metal-HUD: ")}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--kcd-inputs', action='store_true', help='KCD2 projection and consecutive render sizes')
    parser.add_argument('--quality', action='store_true', help='append Quality then Performance to --kcd-inputs')
    parser.add_argument('--dxgi', type=Path, help='path to the DXGI test build, ignored by --verify')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--verify', action='store_true', help='read a completed smoke run without starting Wine')
    global LIVE_START, DIAGNOSTICS
    parser.add_argument('--live-start', action='store_true', help='present real frames while the FG worker initializes')
    parser.add_argument('--diagnostics', action='store_true', help='exercise camera observation and a one-shot triplet')
    args = parser.parse_args()
    LIVE_START, DIAGNOSTICS=args.live_start,args.diagnostics
    if args.quality and not args.kcd_inputs and not args.verify:
        parser.error('--quality requires --kcd-inputs')
    run = app.run_dir(args.name, 'smoke-runs')
    if not args.verify:
        profiles = select_profiles(args.kcd_inputs, args.quality)
        dxgi = (args.dxgi or app.DXGI).expanduser().resolve(strict=True)
        need(dxgi.is_file(), f'expected a DXGI DLL file: {dxgi}')
        cfg = app.inputs()
        with patch.object(app, 'DXGI', dxgi):
            if args.dry_run:
                with tempfile.TemporaryDirectory(dir=app.BASE, prefix='dry-smoke-') as tmp:
                    run_smoke(Path(tmp), cfg, True, profiles)
                return
            run.mkdir()
            print(run, flush=True)
            run_smoke(run, cfg, False, profiles)
    verify(run, args.kcd_inputs, args.quality)


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'smoke: {error}')
