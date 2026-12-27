"""Stage a Cube-verified SDK 2.4.0 package for a separate Windows Steam session."""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import patch

sys.dont_write_bytecode=True
from overlap_trial import app, camera, kcd, PAIR, PREPARED, OUT, route, need
import upload_gap

key='HKCU\\Software\\Wine\\AppDefaults\\KingdomCome.exe'


def setup(run, cube, create=False):
    # Recheck the raw Cube evidence before staging or launching. A timing
    # preset or DLL left over from another run must not silently take over.
    camera.verify_stress(cube,'A',16)
    proof=upload_gap.verify(cube,1536,save=False)
    need(proof==json.loads((cube/'upload.json').read_text()),'Cube evidence changed')
    old=json.loads((cube/'check.json').read_text())
    need(app.STEAM.is_file() and app.KCD.is_file(),'missing Steam or KCD2')
    app.probe.checked(app.KCD.with_name(app.probe.FG),app.probe.SPECS['provider_sha256'])
    dll=upload_gap.DLL
    cfg=kcd.inputs()
    need(cfg['driver'] is None and old['driver'] is None and cfg['shaders'].parent==OUT,'wrong SDK route')
    lib=run/'tail/game.dylib'
    cache=lib.with_name('game-fast-v1.metalarc')
    if create:
        run.mkdir()
        path,hashes=kcd.cube.stage(run,('conv','round','late'))
        need(path==lib,'library stage')
        shutil.copyfile(PREPARED,lib)
        shutil.copyfile(kcd.ARC,cache)
    def tail(mode):
        need(mode=='fast','tail mode')
        return {name:app.sha(run/'tail'/name)for name in app.probe.tail_files(mode) if name.endswith('.metal')}
    with patch.object(app,'DXGI',dll),patch.object(app,'TAIL',lib),patch.object(app.probe,'tail_hashes',tail):
        if create:app.stage(run,cfg)
        env=kcd.settings(app.environment(run,cfg),True)
        env.update(METAL_FG401_CAMERA='kcd2',METAL_FG401_LATENCY='4',METAL_FG_HANDOFF='park',METAL_FG_EARLY_RECORD='1')
        env=app.wrapped(run,cfg,env,app.GAME)
        record=app.manifest(run,cfg,env)
    need(env['WINE_DXGI_PROXY_EXE']==app.KCD.name and env['METAL_FSR4_ORIGINAL_FG']==app.win(app.FG)
        and env['WINEPREFIX']==str(app.PREFIX) and env['MTL_HUD_ENABLED']==env['MTL_HUD_LOG_ENABLED']=='1' and
        env['METAL_FG_HANDOFF']=='park' and env['METAL_FG401_LATENCY']=='4' and
        env['METAL_FG401_UI_CORRECTION']=='1' and env['METAL_FG401_CAMERA']=='kcd2'
        and env['METAL_FG401_ASYNC']=='1' and env['METAL_FG_EARLY_RECORD']=='1'
        and 'METAL_FG_AMD_PACING' not in env and 'D3DM_ENABLE_METALFX' not in env and not any(k.startswith('WF_CUBE_')for k in env),'incorrect session')
    for k in ('tail','dxgi','provider','shaders','native','loader','driver'):
        need(record[k]==old[k],'changed vs Cube '+k)
    need(app.sha(cache)==app.sha(kcd.ARC) and record['dxgi']==app.sha(dll) and app.sha(lib)==app.sha(PREPARED),'changed build')
    manifest=run/'check.json'
    if create:
        with manifest.open('x') as out:json.dump(record,out,indent=2)
    need(record==json.loads(manifest.read_text()),'session changed')
    print('KCD2 package checked against Cube. FG 4.0.2, 4.1.2 Lite, latency 4, park, world camera, HUD.',flush=True)
    return cfg,env


def registry(cfg,*args):
    env={k:os.environ[k]for k in ('HOME','USER','LOGNAME','LANG','TMPDIR','PATH')if k in os.environ}
    env.update(WINEPREFIX=str(app.PREFIX),WINEUSYNC='1',WINE_X64_TRANSLATOR='apple',WINEDEBUG='-all',
       GRAPHICS_BACKEND='d3dmetal',D3DMETAL_RUNTIME_DIR=str(cfg['d3dmetal']),CROSSARCH_RUNTIME_DIR=str(cfg['d3dmetal']))
    result=subprocess.run([cfg['runtime']/'bin/wine','reg.exe',args[0],key,*args[1:]],env=env,cwd=app.STEAM.parent,timeout=25,
        stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
    need(result.returncode==0,'registry command failed '+args[0])
    return result.stdout.decode(errors='replace').replace('\r','')


def profile(cfg):
    value=registry(cfg,'query')
    # Wine reg.exe returns success and one newline for this existing empty key.
    if value=='\n':return None
    need('HKEY_CURRENT_USER\\Software\\Wine\\AppDefaults\\KingdomCome.exe'.lower() in value.lower(),'unexpected Wine profile response')
    rows=[s.strip().split() for s in value.splitlines() if re.match(r'\s*version\s',s,re.I)]
    if not rows:return None
    need(len(rows)==1 and len(rows[0])==3 and rows[0][1]=='REG_SZ','unknown per-app value')
    return rows[0][2]


def game(run,cfg,env):
    kcd.verify_steam(run)
    need(not (run/'game.log').exists() and not (run/'dxgi.log').exists(),'game already requested')
    need(profile(cfg) is None,'existing Wine version, left unchanged')
    try:
        registry(cfg,'add','/v','Version','/d','win11','/f')
        need(profile(cfg)=='win11','version not active')
        app.launch(run,cfg,env,'game')
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            data=(run/'steam.log').read_text(errors='replace')
            if 'FG402_TRANSLATION os=' in data or (run/'dxgi.log').exists():
                print('KCD2 process initialized',flush=True)
                break
            time.sleep(.5)
        else:raise RuntimeError('No DXGI initialization yet')
    finally:
        if profile(cfg)=='win11':
            registry(cfg,'delete','/v','Version','/f')
        need(profile(cfg) is None,'verify Wine profile restoration')
        print('Restored original empty per-game version',flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('check','steam','status','game'))
    parser.add_argument('name',help='fresh game session name for check')
    parser.add_argument('--cube',required=True,help='upload_gap run with --blocks 16 and default pacing')
    args=parser.parse_args()
    run=app.run_dir(args.name)
    cube=app.run_dir(args.cube,'smoke-runs')
    with route(True),patch.object(kcd,'TARGET',PAIR),patch.object(kcd,'PIN',PREPARED):
        cfg,env=setup(run,cube,args.action=='check')
        if args.action=='steam':
            app.launch(run,cfg,env,'steam')
        elif args.action=='status':
            kcd.verify_steam(run)
            print('App profile',profile(cfg))
        elif args.action=='game':
            game(run,cfg,env)


if __name__=='__main__':
    main()
