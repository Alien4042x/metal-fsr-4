"""Use the game DLL unchanged. Limit outstanding DXGI outputs in Cube only."""
import argparse
import csv
import json
import re
from pathlib import Path
import statistics
import sys
from unittest.mock import patch
sys.dont_write_bytecode=True
import async_smoke as fixture
import camera_input

smoke,need=fixture.smoke,fixture.need


def pacing(log,env,expected):
    """A requested mode isn't proof that the swapchain accepted it."""
    need(expected in ('default','even') and
         env.get('METAL_FG_AMD_PACING')==('even' if expected=='even' else None),
         'unexpected pacing request')
    records=[s.strip() for s in log.splitlines() if s.startswith('FG_PACING')]
    mode='FG_PACING mode=even rc=0' if expected=='even' else 'FG_PACING mode=default'
    need(len(records)==2 and records[1]==mode,'missing, duplicate or rejected AMD pacing '+str(records[:3]))
    match=re.fullmatch(r'FG_PACING_SWAPCHAIN query=0 version=(\d+(?:\.\d+)+)',records[0])
    need(match,'missing AMD swapchain version')
    return match.group(1)


def instrument(source,cap,budget,clouds=0):
    edits=[
        ('static UINT W=',Path(__file__).with_suffix('.hpp').read_text()+'\nstatic UINT W='),
        ('const bool menuAB=',f'CubeLatency latency(s.swap,MaxFrames,{cap},{budget});\n  const bool menuAB='),
        ('const auto frameStart=Clock::now();','latency.start(frames);const auto frameStart=Clock::now();'),
        ('const auto copyStart=Clock::now();','latency.end(frames);const auto copyStart=Clock::now();'),
        ('s.fsr.verify();s.fsr.close();','latency.finish(base);s.fsr.verify();s.fsr.close();')]
    if clouds:
        edits.extend([
            ('* colorOnlyPSO=nullptr','* cloudPSO=nullptr,*colorOnlyPSO=nullptr'),
            ('  auto hudPs=shader(','''  {
   auto cloud=pd;
   auto cv=shader("CloudVS","vs_5_0"),cp=shader("CloudPS","ps_5_0");
   cloud.InputLayout={nullptr,0};
   cloud.VS={cv->GetBufferPointer(),cv->GetBufferSize()};
   cloud.PS={cp->GetBufferPointer(),cp->GetBufferSize()};
   check(d->CreateGraphicsPipelineState(&cloud,IID_PPV_ARGS(&cloudPSO)),"cloud background");keep(cloudPSO);
  }
  auto hudPs=shader('''),
            ('list->SetPipelineState(colorOnlyPSO);settings[4]=fsr.jx;',
             'list->SetPipelineState(cloudPSO);settings[4]=fsr.jx;'),
            ('settings[5]=fsr.jy;list->SetGraphicsRoot32BitConstants(0,sceneConstantCount,settings,0);list->DrawInstanced(36,1,0,0);',
             '''settings[5]=fsr.jy;list->SetGraphicsRoot32BitConstants(0,sceneConstantCount,settings,0);
  list->DrawInstanced(3,1,0,0);list->SetPipelineState(colorOnlyPSO);list->DrawInstanced(36,1,0,0);
  printf("CLOUD_DRAW steps=%u\\n",'''+str(clouds)+');')])
    for old,new in edits:
        need(source.count(old)==1,'fixture changed at '+old)
        source=source.replace(old,new)
    return source


def summarize(rows,cap,count=None,adaptive=False):
    keys='i cap start returned released before after first second'.split()
    count=smoke.COUNT if count is None else count
    need(12<=count<=360 and len(rows)==count*len(smoke.QUALITY_PROFILES),'incomplete latency run')
    samples=[]
    budgets='budget' in rows[0]
    need(budgets or not adaptive,'missing adaptive budget')
    avg=0
    prev=seen=prior=0
    for i,raw in enumerate(rows):
        need(set(raw)==set(keys+(['budget'] if budgets else [])) and all(v is not None and str(v).isdigit() for v in raw.values()),
             'bad latency record')
        idx,limit,t,r,e,b,a,f,s=[int(raw[k]) for k in keys]
        n=2*(i+1)
        need(i==idx and cap==limit and t>0 and prev<=t<=r<=e,'bad input timestamps')
        need(prior<=b<=a<=n and max(t,seen)<=f<=s and (cap or a==b),'bad DXGI timeline')
        if adaptive:
            dt=r-int(rows[i-1]['returned']) if i else 0
            if i%count==0 or not 0<dt<80000:avg=0
            else:avg=(3*avg+dt)//4 if avg else dt
            need(cap==2 and int(raw['budget'])==(min(5000,avg-25000) if avg>=26000 else 0),
                 'adaptive budget mismatch')
        if 8<=i%count<count-2:
            enabled=bool(cap and int(raw.get('budget',1)))
            samples.append(dict(first=(f-t)/1000,pair=(s-t)/1000,wait=(e-r)/1000,enabled=enabled,
                                pending=n-a,period=(e-prev)/1000,timeout=int(enabled and n-a>cap)))
        prev,seen,prior=e,s,a
    def metrics(v):
        def q(k,p=.5):
            xs=sorted(a[k] for a in v)
            return round(statistics.median(xs) if p==.5 else xs[int(len(xs)*p)],3)
        return dict(n=len(v),fps=round(1000/statistics.mean(a['period'] for a in v),2),
                    pair_ms=q('pair'),first_ms=q('first'),p95_pair_ms=q('pair',.95),
                    wait_ms=q('wait'),pending=q('pending'),enabled=sum(a['enabled'] for a in v),
                    timeouts=sum(a['timeout'] for a in v))
    count-=10
    return dict(cap=cap,all_profiles=metrics(samples),performance=metrics(samples[:count]+samples[-count:]))


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--cap',type=int,required=True,choices=(0,1,2))
    cli.add_argument('--budget-us',type=int,default=15000,choices=(5000,15000))
    cli.add_argument('--temporal',choices=('stock','join','cache','combo','lite412'))
    cli.add_argument('--precise',action='store_true',help='benchmark only: yield until poll deadline instead of sleeping')
    cli.add_argument('--no-metalfx',action='store_true',help='omit the optional D3DMetal MetalFX flag for matched controls')
    cli.add_argument('--count',type=int,default=46)
    cli.add_argument('--triplet',action='store_true')
    cli.add_argument('--adaptive',action='store_true',help='use recent Present cadence, up to 5 ms')
    cli.add_argument('--pacing',choices=('default','even'),default='default')
    cli.add_argument('--schedule',help='A adaptive, G longer gate, L late camera after sky, H/D/F respectively with one HUD fence, P/B like F with a 0/2.5 ms sky budget')
    cli.add_argument('--replay',action='store_true',help='zero camera translation for matched captures')
    cli.add_argument('--clouds',type=int,default=0,choices=(0,16,32,48,64,96,128))
    cli.add_argument('--dry-run',action='store_true')
    opt=cli.parse_args()
    if opt.schedule is not None and (not opt.adaptive or not opt.clouds or
            not re.fullmatch('[AGLFHDPB]{1,32}',opt.schedule) or opt.count%len(opt.schedule)):
        cli.error('need --adaptive, clouds and a sequence of A/G/L/H/D/F/P/B dividing count')
    if opt.replay and not opt.schedule:
        cli.error('replay requires schedule')
    if opt.adaptive and (opt.cap or opt.budget_us!=15000):
        cli.error('adaptive mode requires --cap 0 and no fixed budget')
    if opt.count!=46 and not opt.temporal:
        cli.error('specify --temporal for extended runs, including stock')
    opt.temporal=opt.temporal or 'stock'
    lite=opt.temporal=='lite412'
    source=smoke.kcd_source
    def edit(*args):
        src=instrument(source(*args),opt.cap,opt.budget_us,opt.clouds)
        return camera_input.instrument(src) if opt.schedule else src
    prepare=smoke.prepare
    def scene(*args):
        fx,prefix,env=prepare(*args)
        if lite:
            env.pop('METAL_FSR4_NEURAL_HEIGHT',None)
        if lite or opt.no_metalfx:
            env.pop('D3DM_ENABLE_METALFX',None)
        if opt.pacing=='even':env['METAL_FG_AMD_PACING']='even'
        if opt.precise:env['WF_CUBE_PRECISE']='1'
        if opt.schedule:env['WF_CUBE_SCHEDULE']=opt.schedule
        if opt.replay:env['WF_CUBE_REPLAY']='1'
        if opt.adaptive:env['WF_CUBE_LATE_INPUT']='1'
        if opt.clouds:
            path=fx/'scene_ffx_gamepath.hlsl'
            need(not path.is_symlink() and path.stat().st_nlink==1,'expected private shader copy')
            with path.open('a') as f:
                f.write(f'\n#define CLOUD_STEPS {opt.clouds}\n')
                f.write(Path(__file__).with_name('clouds.hlsl').read_text())
        return fx,prefix,env
    project=fixture.app.PROJECT
    w=project/'.local/fg401/async-check'
    args=[opt.name,'--dll',str(w/'game.dll'),'--pinned',str(project/'.local/fg401/cube-optim/pinned.dylib'),
          '--archive',str(w/'warm.metalarc')]
    need((w/'warm.metalarc').is_file(),'missing Wine shader archive')
    need(12<=opt.count<=360,'invalid block length')
    cfg=fixture.app.inputs()
    if lite:
        dest=project/'.local/fsr412'
        cfg.update(native=(dest/'cube/native.dylib').resolve(strict=True),assets=dest.resolve(strict=True))
        graph_sha=fixture.app.sha(dest/'matrix/graph.json')
        shader=dest/'cube/rcas.metal'
        need(shader.is_file() and all((dest/'matrix'/x).is_file() for x in ('standard.bin','ultra.bin')),
             'build the full-size Lite graph and Cube adapter first')
    elif opt.temporal!='stock':
        dest=w/opt.temporal
        cfg.update(native=(dest/'native.dylib').resolve(strict=True),assets=(dest/'assets').resolve(strict=True))
    if opt.triplet:args.append('--diagnostics')
    with patch.object(smoke,'kcd_source',edit),patch.object(smoke,'COUNT',opt.count), \
            patch.object(fixture.app,'inputs',lambda:dict(cfg)),patch.object(smoke,'prepare',scene):
        fixture.main(args+(['--dry-run'] if opt.dry_run else []))
    if not opt.dry_run:
        folder=fixture.app.run_dir(opt.name,'smoke-runs')
        manifest=json.loads((folder/'check.json').read_text())
        need(manifest['native']==fixture.app.sha(cfg['native']) and
             manifest['environment']['METAL_FSR4_ASSET_ROOT']==str(cfg['assets']),'wrong upscaler')
        log=(folder/'game.log').read_text(errors='replace')
        version=pacing(log,manifest['environment'],opt.pacing)
        markers=[line.strip() for line in log.splitlines() if line.startswith('CUBE_TEMPORAL ')]
        expected=[] if (opt.temporal=='stock' or lite) else [
            f'CUBE_TEMPORAL fused={2 if opt.temporal=="combo" else 1} cache={int(opt.temporal!="join")}']*5
        need(markers==expected,'unexpected temporal kernel sequence')
        need(log.count('CUBE_POLL precise=1')==int(opt.precise),'poll policy mismatch')
        draws=[line.strip() for line in log.splitlines() if line.startswith('CLOUD_DRAW ')]
        need(draws==([f'CLOUD_DRAW steps={opt.clouds}']*(opt.count*5) if opt.clouds else []),'cloud draws')
        with (folder/'latency.csv').open() as f:
            result=summarize(list(csv.DictReader(f)),2 if opt.adaptive else opt.cap,opt.count,opt.adaptive)
        result.update(temporal=opt.temporal,count=opt.count,triplet=opt.triplet,clouds=opt.clouds,
                      shader=fixture.app.sha(shader if lite else cfg['assets']/'shaders/fsr4_metal_temporal.metal'))
        if lite:
            import lite412
            need(not {'METAL_FSR4_NEURAL_HEIGHT','D3DM_ENABLE_METALFX'} & manifest['environment'].keys(),
                 'unexpected legacy cap or MetalFX setting')
            result['upscaler']=lite412.measure(log,smoke.QUALITY_PROFILES,opt.count,graph_sha)
        result['budget_us']=5000 if opt.adaptive else opt.budget_us
        result['adaptive']=opt.adaptive
        result.update(pacing=opt.pacing,swapchain=version,precise=opt.precise)
        if opt.schedule:
            need(manifest['environment'].get('WF_CUBE_SCHEDULE')==opt.schedule,'schedule not set')
            camera_input.report(folder,opt.schedule,opt.count,opt.replay)
            result.update(schedule=opt.schedule,replay=opt.replay)
        print(json.dumps(result))
        (folder/'latency.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':
    main()
