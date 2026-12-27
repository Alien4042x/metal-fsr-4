"""Use the verified 4.1.2 Lite pair with the game-specific async AMD 4.0.1 proxy."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

from lite import BASE, need
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'fg401/game/perf'))
import async_smoke as fixture
from steam_async import verify_steam

app, cube, smoke = fixture.app, fixture.cube, fixture.smoke
CHECK=app.probe.OUT/'async-check'
DLL=CHECK/'game.dll'
UI_DLL=CHECK/'game-ui.dll'
PIN=app.probe.OUT/'cube-optim/pinned.dylib'
ARC=CHECK/'warm.metalarc'
TARGET=BASE/'kcd'


def inputs():
    cfg=app.inputs()
    cfg.update(loader=TARGET/app.probe.LOADER,native=TARGET/'native.dylib',assets=BASE)
    need(b'4.1.2 Lite WineForge experimental' in cfg['loader'].read_bytes() and
         b'KCD_LITE pid=' in cfg['native'].read_bytes(),'build --kcd first')
    return cfg


def settings(env,ui=False):
    env.pop('METAL_FSR4_NEURAL_HEIGHT',None)
    env.pop('D3DM_ENABLE_METALFX',None)
    env['METAL_FG401_ASYNC']='1'
    if ui:
        env.update(METAL_FG401_UI_CORRECTION='1',METAL_FG401_LATENCY='0')
    return env


@contextmanager
def lite_fixture(count,transform=None,ui=False):
    cfg=inputs()
    source, prepare=smoke.kcd_source,smoke.prepare
    def scene(*args):
        body=source(*args)
        old='active.versionId==selected'
        need(body.count(old)==1,'unexpected version query')
        body='#define WF_FSR412_LITE 1\n'+body.replace(old,old+
            '&&active.versionName&&strcmp(active.versionName,"4.1.2 Lite WineForge experimental")==0')
        return transform(body) if transform else body
    def stage(*args):
        fx,prefix,env=prepare(*args)
        return fx,prefix,settings(env,ui)
    with patch.object(app,'inputs',lambda:dict(cfg)),patch.object(smoke,'COUNT',count), \
            patch.object(smoke,'kcd_source',scene),patch.object(smoke,'prepare',stage):
        yield


def probe(dry,name='lite412loader',ui=False):
    with lite_fixture(16 if ui else 12,ui=ui):
        fixture.main([name,'--dll',str(UI_DLL if ui else DLL),'--pinned',str(PIN),'--archive',str(ARC)]
                     +(['--diagnostics'] if ui else [])
                     +(['--dry-run'] if dry else []))
    if dry:
        return
    save_proof(app.run_dir(name,'smoke-runs'),ui)


def save_proof(run,ui):
    log=(run/'game.log').read_text(errors='replace')
    frames=80 if ui else 60
    need(log.count('model=4.1.2 lazy=1 verified=1')==5 and
         log.count('CONTEXT_CREATE_BEGIN provider=4.1.2 Lite WineForge experimental')==5 and
         log.count('DLL_NATIVE_FRAME frame=')==frames and 'FAIL DLL_NATIVE' not in log and
         'FAIL native full frame' not in log,'loader/native verification failed')
    evidence=json.loads((run/'check.json').read_text())
    if ui:
        trace=(run/'dxgi.log').read_text()
        env=evidence['environment']
        need(evidence['dxgi']==app.sha(UI_DLL) and env['METAL_FG401_UI_CORRECTION']=='1' and
             env['METAL_FG401_LATENCY']=='0' and 'INPUT_POLICY' not in trace and
             'UI_REFERENCE recorded=2' in trace and 'TRIPLET status=saved' in trace and
             'FG401_VERIFIED id=f600000081000001 name=4.0.1' in log,'UI probe mismatch')
    proof={k:evidence[k] for k in ('loader','native','dxgi','tail','provider','driver')}
    proof['graph']=app.sha(BASE/'matrix/graph.json')
    proof['rcas']=app.sha(BASE/'cube/rcas.metal')
    (TARGET/('verified-ui.json' if ui else 'verified.json')).write_text(json.dumps(proof,indent=2)+'\n')
    print(f'Verified Lite list, active version, native identity and {frames} frames')


def session(run,action):
    manifest=run/'check.json'
    if action!='check':
        previous=json.loads(manifest.read_text())['environment']
        need(previous.get('METAL_FG401_CAMERA')=='kcd2','stage a fresh world-camera session')
    dll=CHECK/'world-camera/dxgi.dll'
    cfg=inputs()
    need(app.STEAM.is_file() and app.KCD.is_file(),'Steam or KCD2 missing')
    app.probe.checked(app.KCD.with_name(app.probe.FG),app.probe.SPECS['provider_sha256'])
    # The current preflight supplies the hashes for launch. An old binary
    # benchmark archive should never be needed to stage a fresh checkout.
    shaders=[k for k in app.probe.tail_files('fast') if k.endswith('.metal')]
    need(len(set(shaders))==len(shaders)==182,'incomplete fast graph')
    lib=run/'tail/game.dylib'
    cache=lib.with_name('game-fast-v1.metalarc')
    if action=='check':
        path,staged=cube.stage(run,('conv','round','late'))
        need(lib==path,'invalid staged library')
        expected=staged('fast')
        shutil.copyfile(PIN,lib)
        shutil.copyfile(ARC,cache)
    def hashes(mode):
        need(mode=='fast','wrong mode')
        return {k:app.sha(lib.parent/k) for k in shaders}
    with patch.object(app,'DXGI',dll),patch.object(app,'TAIL',lib), \
            patch.object(app.probe,'tail_hashes',hashes):
        if action=='check':
            app.stage(run,cfg)
        game_env=settings(app.environment(run,cfg),True)
        game_env.update(METAL_FG401_LATENCY='3',METAL_FG401_CAMERA='kcd2')
        env=app.wrapped(run,cfg,game_env,app.GAME)
        record=app.manifest(run,cfg,env)
    record.update(graph=app.sha(BASE/'matrix/graph.json'),rcas=app.sha(BASE/'cube/rcas.metal'),
                  archive=app.sha(cache))
    need(record['archive']==app.sha(ARC) and record['tail']['game.dylib']==app.sha(PIN) and
         record['loader']==app.sha(cfg['loader']) and record['dxgi']==app.sha(dll),'staging mismatch')
    need(env['WINE_DXGI_PROXY_EXE']==app.KCD.name and env['MTL_HUD_ENABLED']=='1' and
         env['MTL_HUD_LOG_ENABLED']=='1' and env['METAL_FG401_ASYNC']=='1' and
         env['METAL_FSR4_ASSET_ROOT']==str(BASE) and 'METAL_FSR4_NEURAL_HEIGHT' not in env and
         'D3DM_ENABLE_METALFX' not in env,'wrong routing')
    need(env.get('METAL_FG401_UI_CORRECTION')=='1' and env.get('METAL_FG401_LATENCY')=='3',
         'expected UI correction and shorter pacing')
    proof_file=CHECK/'world-camera/verified.json'
    need(TARGET==CHECK/'response-transfer' and env['METAL_FG401_CAMERA']=='kcd2'
         and b'CAMERA_PAYLOAD id=' in dll.read_bytes(),'missing world camera or transfer pair')
    if action=='check':
        need(record['tail']=={**expected,'game.dylib':app.sha(PIN)},'unexpected staged shader')
        manifest.write_text(json.dumps(record,indent=2)+'\n')
        print('Staged KCD2, Lite + async AMD FG + Apple HUD. No processes started.')
        return
    proof=json.loads(proof_file.read_text())
    need(record==json.loads(manifest.read_text()) and set(proof)==
         {'loader','native','dxgi','tail','provider','driver','graph','rcas'} and
         all(record[k]==v for k,v in proof.items()),'staged configuration or verified binaries changed')
    if action=='game':
        verify_steam(run)
    app.launch(run,cfg,env,action)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action',choices=['dry','probe','check','steam','game'])
    cli.add_argument('name',nargs='?')
    cli.add_argument('--ui-correction',action='store_true',help='enable UI correction for the static Cube control (always on in KCD2)')
    cli.add_argument('--city',action='store_true',help='explicitly select the live camera profile (default for KCD2)')
    args=cli.parse_args()
    if args.city:
        need(args.action in ('check','steam','game') and args.name,'stage a named city test')
    if args.action!='probe':
        TARGET=CHECK/'response-transfer'
    if args.action=='dry':
        import camera_fixture
        camera_fixture.run('dryworld',CHECK/'world-camera/dxgi.dll',TARGET,True)
        with tempfile.TemporaryDirectory(dir=app.BASE,prefix='kcd412-test-') as tmp:
            session(Path(tmp),'check')
    elif args.action=='probe':
        probe(False,args.name or ('lite412ui' if args.ui_correction else 'lite412loader'),args.ui_correction)
    else:
        run=app.run_dir(args.name or 'k412a')
        if args.action=='check':
            run.mkdir()
            try:
                session(run,'check')
            except BaseException:
                shutil.rmtree(run)
                raise
        else:
            session(run,args.action)
