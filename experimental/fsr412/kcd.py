"""Use the verified 4.1.2 Lite pair with the game-specific async AMD 4.0.1 proxy."""
import argparse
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
PIN=app.probe.OUT/'cube-optim/pinned.dylib'
ARC=CHECK/'warm.metalarc'
TARGET=BASE/'kcd'


def inputs():
    cfg=app.inputs()
    cfg.update(loader=TARGET/app.probe.LOADER,native=TARGET/'native.dylib',assets=BASE)
    need(b'4.1.2 Lite WineForge experimental' in cfg['loader'].read_bytes() and
         b'KCD_LITE pid=' in cfg['native'].read_bytes(),'build --kcd first')
    return cfg


def settings(env):
    env.pop('METAL_FSR4_NEURAL_HEIGHT',None)
    env.pop('D3DM_ENABLE_METALFX',None)
    env['METAL_FG401_ASYNC']='1'
    return env


def probe(dry,name='lite412loader'):
    cfg=inputs()
    source, prepare=smoke.kcd_source,smoke.prepare
    def scene(*args):
        body=source(*args)
        old='active.versionId==selected'
        need(body.count(old)==1,'unexpected version query')
        return '#define WF_FSR412_LITE 1\n'+body.replace(old,old+
            '&&active.versionName&&strcmp(active.versionName,"4.1.2 Lite WineForge experimental")==0')
    def stage(*args):
        fx,prefix,env=prepare(*args)
        return fx,prefix,settings(env)
    with patch.object(app,'inputs',lambda:dict(cfg)),patch.object(smoke,'COUNT',12), \
            patch.object(smoke,'kcd_source',scene),patch.object(smoke,'prepare',stage):
        fixture.main([name,'--dll',str(DLL),'--pinned',str(PIN),'--archive',str(ARC)]
                     +(['--dry-run'] if dry else []))
    if dry:
        return
    run=app.run_dir(name,'smoke-runs')
    log=(run/'game.log').read_text(errors='replace')
    need(log.count('model=4.1.2 lazy=1 verified=1')==5 and
         log.count('CONTEXT_CREATE_BEGIN provider=4.1.2 Lite WineForge experimental')==5 and
         log.count('DLL_NATIVE_FRAME frame=')==60 and 'FAIL DLL_NATIVE' not in log and
         'FAIL native full frame' not in log,'loader/native verification failed')
    evidence=json.loads((run/'check.json').read_text())
    proof={k:evidence[k] for k in ('loader','native','dxgi','tail','provider','driver')}
    proof['graph']=app.sha(BASE/'matrix/graph.json')
    proof['rcas']=app.sha(BASE/'cube/rcas.metal')
    (TARGET/'verified.json').write_text(json.dumps(proof,indent=2)+'\n')
    print('Verified Lite list, active version, native identity and 60 frames')


def session(run,action):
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
    with patch.object(app,'DXGI',DLL),patch.object(app,'TAIL',lib), \
            patch.object(app.probe,'tail_hashes',hashes):
        if action=='check':
            app.stage(run,cfg)
        env=app.wrapped(run,cfg,settings(app.environment(run,cfg)),app.GAME)
        record=app.manifest(run,cfg,env)
    record.update(graph=app.sha(BASE/'matrix/graph.json'),rcas=app.sha(BASE/'cube/rcas.metal'),
                  archive=app.sha(cache))
    need(record['archive']==app.sha(ARC) and record['tail']['game.dylib']==app.sha(PIN) and
         record['loader']==app.sha(cfg['loader']) and record['dxgi']==app.sha(DLL),'staging mismatch')
    need(env['WINE_DXGI_PROXY_EXE']==app.KCD.name and env['MTL_HUD_ENABLED']=='1' and
         env['MTL_HUD_LOG_ENABLED']=='1' and env['METAL_FG401_ASYNC']=='1' and
         env['METAL_FSR4_ASSET_ROOT']==str(BASE) and 'METAL_FSR4_NEURAL_HEIGHT' not in env and
         'D3DM_ENABLE_METALFX' not in env,'wrong routing')
    manifest=run/'check.json'
    if action=='check':
        need(record['tail']=={**expected,'game.dylib':app.sha(PIN)},'unexpected staged shader')
        manifest.write_text(json.dumps(record,indent=2)+'\n')
        print('Staged KCD2, Lite + async AMD FG + Apple HUD. No processes started.')
        return
    proof=json.loads((TARGET/'verified.json').read_text())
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
    args=cli.parse_args()
    if args.action=='dry':
        probe(True)
        with tempfile.TemporaryDirectory(dir=app.BASE,prefix='kcd412-test-') as tmp:
            session(Path(tmp),'check')
    elif args.action=='probe':
        probe(False,args.name or 'lite412loader')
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
