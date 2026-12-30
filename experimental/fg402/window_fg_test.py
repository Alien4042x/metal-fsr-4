#!/usr/bin/env python3
"""Recreate packed DXGI FG on one device, including a window with no upscales."""
import argparse
import csv
import json
from functools import partial
from pathlib import Path
import re
import tempfile
from unittest.mock import patch

import profile_fg_test as profile
from native_cube import need

cube = profile.cube
INTRO = (1280, 720)


def windows(scene):
    edits = [
        ('struct Scene {', 'static ID3D12Device* retainedDevice=nullptr;\nstruct Scene {'),
        ('check(D3D12CreateDevice(adapter,D3D_FEATURE_LEVEL_12_0,IID_PPV_ARGS(&d)),"device");keep(d);',
         '''if(!retainedDevice)
   check(D3D12CreateDevice(adapter,D3D_FEATURE_LEVEL_12_0,IID_PPV_ARGS(&retainedDevice)),"device");
  d=retainedDevice;d->AddRef();keep(d);'''),
        ('  IDXGISwapChain1* originalSwap=nullptr;', '''
  if(auto splash=GetDlgItem(GetParent(window),71)){
   auto intro=sd;intro.Width=1280;intro.Height=720;
   IDXGISwapChain1* temp=nullptr;
   check(f->CreateSwapChainForHwnd(q,splash,&intro,nullptr,nullptr,&temp),"splash");
   temp->Release();puts("WINDOW_SPLASH released=1");
  }
  IDXGISwapChain1* originalSwap=nullptr;'''),
        ('  int result=1;const std::wstring base=dir;', '''
  auto child=[&](int id){return CreateWindowW(L"STATIC",L"",WS_CHILD|WS_VISIBLE,0,0,ViewW,ViewH,
       window,reinterpret_cast<HMENU>(intptr_t(id)),wc.hInstance,nullptr);};
  HWND intro=child(70),splash=child(71);need(intro&&splash,"extra children");
  int result=1;const std::wstring base=dir;'''),
        ('result=runScene(window,canvas,label,base);', r'''
    const auto targetW=W,targetH=H;
    W=1280;H=720;RW=W/2;RH=H/2;
    puts("WINDOW_BEGIN first");
    result=runScene(window,intro,label,base);
    if(!result&&MoveFileW((base+L"\\frames.csv").c_str(),(base+L"\\intro.csv").c_str())&&
       MoveFileW((base+L"\\cadence.csv").c_str(),(base+L"\\intro-cadence.csv").c_str())){
      W=targetW;H=targetH;RW=W/2;RH=H/2;
      puts("WINDOW_BEGIN second");
      result=runScene(window,canvas,label,base);
    }else result=1;
    if(retainedDevice)retainedDevice->Release();
    ''')]
    for before, after in edits:
        need(scene.count(before) == 1, 'window fixture changed: ' + before)
        scene = scene.replace(before, after)
    return scene


def check(log, trace, frames, rows, case, dimensions, *args, folder):
    total = profile.COUNT
    with (folder / 'intro.csv').open() as f:
        first = list(csv.DictReader(f))
    with (folder / 'intro-cadence.csv').open() as f:
        intro = list(csv.DictReader(f))
    need(log.count('WINDOW_SPLASH released=1') == 2, 'missing splash teardown')
    need(not any(marker in log + trace for marker in ('FAIL ', 'FG_GAME_FALLBACK', 'FG_GAME_QUARANTINE',
             'ERROR ', 'CAMERA_MISS', 'FG_GAME_FATAL', 'CAMERA unavailable')), 'unexpected failure')
    need(log.count('PASS direct_ffx_cube frames=8 ') == 2, 'both scenes must finish')
    need(trace.count(' CONTEXT version=4.0.2 ') == 2, 'did not activate both contexts')
    need(trace.count(' CAMERA_UPLOAD frames=8 misses=0 ') == 2, 'lost camera across windows')
    need(trace.count(' DONE sequence=1 frame=0 metal=182 dx12=9 shared=1 ') == 2, 'missing Metal work')
    need(len(rows) == len(intro) == total, 'missing presentation records')
    expected = [INTRO, (int(dimensions['WF_CUBE_WIDTH']), int(dimensions['WF_CUBE_HEIGHT']))]
    for i, (w, h) in enumerate(expected):
        rendered = [first, frames][i]
        need(len(rendered) == total, 'incomplete scene')
        for n, (frame, row) in enumerate(zip(rendered, [intro, rows][i]), 1):
            need([int(frame[k]) for k in ('frame','backend','fsr4_dispatches','original_dispatches')] ==
                 [n-1,4,n,0], 'unexpected upscaler')
            need(row['mode'] == 'amd402' and [int(row[k]) for k in
                 ('width','height','render_width','render_height')] == [w,h,w//2,h//2], 'wrong display')
            need(all(int(row[k]) == n for k in ('generated','captured','game_ok','queue_copies'))
                 and all(int(row[k]) == 0 for k in ('failures','missing','other_status')), 'missed frame')
    return dict(displays=expected, splash_windows=2, games=2, originals=total*2,
                generated=total*2, fg='4.0.2', upscaler='4.1.2')


def run(root, candidate, runtime, size, build_only=False):
    dims = cube.sizes(size, None)
    cfg = {} if build_only else json.loads((profile.ROOT / '.local/fg401/inputs.json').read_text())
    args = argparse.Namespace(standalone_316=None, candidate=candidate, omit_metal=False,
                              runtime=runtime, ntdll=None, direct=candidate/cube.FG, build_only=build_only)
    scene = profile.fixture.scene
    with patch.object(profile.fixture, 'scene', lambda src: windows(scene(src))), \
         patch.object(cube, 'EXE', profile.EXE), patch.object(cube, 'build', partial(profile.build, dimensions=dims)):
        libs = cube.stage(root, args, cfg)
    if build_only:
        return
    if (root / 'runtime/lib/d3dmetal').is_dir():
        cfg['d3dmetal'] = str(root / 'runtime/lib/d3dmetal')
    with patch.object(profile, 'check', partial(check, folder=root/'11')):
        profile.run(root, cfg, ['11'], dims, libs)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--candidate', type=Path, required=True)
    cli.add_argument('--runtime', type=Path, required=True)
    cli.add_argument('--size', type=cube.dimensions, default=(1920,1080))
    cli.add_argument('--build-only', action='store_true')
    args = cli.parse_args()
    with tempfile.TemporaryDirectory(dir=profile.BUILD, prefix='window-fg-') as name:
        run(Path(name), args.candidate, args.runtime, args.size, args.build_only)
