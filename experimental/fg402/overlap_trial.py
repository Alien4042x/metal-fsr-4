"""Hidden SDK 2.4.0 Cube. Separate renderer cooperation from FG scheduling."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
from unittest.mock import patch

sys.dont_write_bytecode=True
import gpu_replay as gp
from gpu_replay import DLL,OUT,app,smoke,kcd,sustain,camera,route,early,swap,need,PAIR
import bridge_profile as profile

PREPARED=OUT/'overlap.dylib'


def build():
    subprocess.run(gp.FLAGS+['-dynamiclib','-DWF_FG402_PREPARE_NEXT',gp.TAIL/'metal.mm',
                             '-o',PREPARED],check=True)


def schedule_sky(source):
    # Q still uses its usual HUD submission and the same scene workload.
    old='s.earlySky=std::strchr("12RSW",method)!=nullptr;'
    marker='    s.skyBeforeInput();'
    need(source.count(old)==source.count(marker)==1,'sky scheduling point changed')
    return source.replace(old,"s.earlySky=method=='Q';").replace(marker,marker+
        r'''printf("PREINPUT_SKY %u %lld\n",frames,latency.now());''')

def verify_sky(log,count):
    marks=re.findall(r'^PREINPUT_SKY (\d+) (\d+)$',log,re.M)
    samples=re.findall(r'^INPUT_SAMPLE (\d+) Q (\d+) (\d+) ',log,re.M)
    need(len(marks)==len(samples)==count==log.count('PREINPUT_SKY '),'missing sky draw or camera input')
    need(all(int(i)==int(j)==k and int(start)<int(done)<=int(at)
             for k,((i,done),(j,start,at)) in enumerate(zip(marks,samples))),'early camera read or repeated draw')


def verify_prepared(game,enabled):
    # Native stderr can split a Wine stdout write. Only detach a complete
    # marker from recognizable Cube output, retaining order and cardinality.
    game=re.sub(r'^(SCENE_AUX_TIMING frame=1 [^\n]*|CONTINUATION_API slot=\d+ name=\w+)'
                r'(FG402_PREPARED first=\d+ count=\d+ frame=1)\n',r'\2\n\1',game,flags=re.M)
    marks=re.findall(r'^FG402_PREPARED first=(\d+) count=(\d+) frame=1$',game,re.M)
    need(marks==([('2','147'),('154','35')] if enabled else []) and
         game.count('FG402_PREPARED ')==len(marks),'wrong Metal preparation')


def capture(name,method,sky,dry,dll):
    """Fixed camera trajectory, jitter and dense 56-step pixel shader."""
    prepare,scene=smoke.prepare,camera.scene
    def stage(*params):
        fx,prefix,env=prepare(*params)
        env.update(WF_CUBE_PRECISE='1',WF_CUBE_SCHEDULE=method,WF_CUBE_REPLAY='1')
        shader=fx/'scene_ffx_gamepath.hlsl'
        need(not shader.is_symlink() and shader.stat().st_nlink==1,'private shader required')
        with shader.open('a') as f:
            f.write('\n#define CLOUD_STEPS 56\n'+Path(swap.lead.__file__).with_name('clouds.hlsl').read_text())
        return fx,prefix,env

    def transform(source):
        source=swap.lead.scene(source)
        # No camera motion from wall time in this diagnostic. The fixture
        # binds its frame-indexed camera and checks the AMD payloads.
        token=r'printf("CLOUD_DRAW steps=%u\n",48);'
        need(source.count(token)==1,'unexpected cloud draw')
        source=source.replace(token,token.replace(',48)',',56)'))
        return scene(schedule_sky(source) if sky else source)

    with patch.object(smoke,'prepare',stage), patch.object(camera,'scene',transform), \
            patch.dict(camera.SETTINGS,METAL_FG401_LATENCY='4'):
        camera.run(name,dll,PAIR,dry,diagnostics=True)


def window(rows):
    need(len(rows)==86,'missing samples')
    # Keep unresolved windows in place. Apply the same resolution test
    # as for the whole run, without attributing missed polls to the GPU.
    merged=sum(row['merged'] for row in rows)
    poll=swap.lead.q([row['poll'] for row in rows],.95)
    if merged>=len(rows)*.05 or poll>4:
        return dict(n=len(rows),merged=merged,p95_poll=poll,dxgi_fps=None)
    return swap.lead.describe(rows)


def check_run(folder,order,dll,timeline=False):
    count=96*len(order)
    cfg=json.loads((folder/'check.json').read_text())
    need(cfg['environment']['MTL_HUD_ENABLED']=='1','Apple HUD configuration changed')
    hashes=swap.verify_run(folder,True,dll,count,4)
    game=(folder/'game.log').read_text(errors='replace')
    trace=(folder/'dxgi.log').read_text()
    swap.lead.check_policy(trace,4)
    info=swap.inventory(game)
    need(info['providers'][info['active']]=='3.1.7','wrong swapchain')
    camera.verify_stress(folder,order if len(set(order))>1 else order[0],len(order))
    points=swap.lead.analyze(folder,order,96,stress=True)
    by_method={k:swap.workload(v) for k,v in points.items()}
    saved=json.loads((folder/'lead.json').read_text())
    need(saved['by_steps']==(by_method[order[0]] if len(by_method)==1 else by_method) and
         saved['fg']=='4.0.2' and saved['queue_mode']==4 and saved['order']==order,'wrong timing report')
    blocks=[]
    for i,key in enumerate(order):
        rows=[p for p in points[key] if p['i']//96==i]
        row=window(rows)
        row.update(method=key,steps=(48,56)[i%2])
        blocks.append(row)
    report=dict(hashes=hashes,by_method=by_method,blocks=blocks)
    if timeline:
        report.update(gpu=saved['gpu_intervals_ms'],transfer=saved['transfer_ms'])
    else:
        report['desktop']=sustain.desktop(json.loads((folder/'agx.json').read_text()),blocks)
    return report


def trial_input(i):
    # Each workload sees both orders in four consecutive 96-input blocks.
    return (i//48)%2!=(i//192)%2


def paired_results(points,blocks):
    need(blocks%4==0 and len(points)==86*blocks,'need complete pairs of workload blocks')
    result={}
    for selected,key in ((False,'control'),(True,'candidate')):
        group=[p for p in points if trial_input(p['i'])==selected and 8<=p['i']%48<46]
        need(len(group)==38*blocks and len(set(p['i'] for p in group))==len(group),'unequal windows')
        result[key]=swap.workload(group)
        need(all(row['n']==19*blocks and row['stop_n']>0 for row in result[key].values()),
             'unbalanced load or missing camera stops')
    return result


def verify_adaptive(trace,count,enabled,paired=False):
    rows=re.findall(r' INPUT_ADAPT id=(\d+) epoch=(\d+) gpu_us=(\d+) first_us=(-?\d+) '
                    r'ready_us=(-?\d+) finish_us=(-?\d+) target_us=(-?\d+) wait_us=(\d+) budget_us=(\d+) left=(\d+) late=([01])$',trace,re.M)
    need(len(rows)==trace.count(' INPUT_ADAPT '),'malformed adaptive record')
    expected=[i for i in range(8,count+1,16) if enabled or (paired and trial_input(i-1))]
    need([int(row[0]) for row in rows]==expected,'wrong adaptive schedule')
    hits=deferred=warm_hits=recovered=0
    valid=[]
    for row in rows:
        i,epoch,gpu,first,ready,finish,target,wait,budget,left,late=map(int,row)
        need(i==epoch and 0<budget<=16800,'wrong Metal job or budget')
        # A timeout may legitimately release a stalled game with more
        # outputs queued. Never accept that as a successful two-output test.
        need(left<=2 and 0<=ready<=wait,'queue did not drain to the target')
        need(0<=finish<=wait if late else finish==-1,'wrong final event')
        if not gpu:
            need(first==target==0 and (late or wait>=budget or left<2),'invalid fallback')
            continue
        cap=min(budget,finish+min(gpu//8,800)) if late else budget
        need(first<=wait and target==min(max(first+gpu*4//5,ready+gpu*3//2),cap),'incorrect Metal deadline')
        deferred+=int(target>first+gpu*4//5)
        recovered+=int(late and left==2 and target>max(finish,ready))
        need(left<2 or wait>=target,'premature wake')
        valid.append(gpu)
        if left==2 and not late and wait<budget:
            hits+=1
            warm_hits+=int(i>=60)
    if (enabled or paired) and count>camera.COUNT:
        need(len(set(valid))>1,'missing GPU timing variation')
        need(warm_hits>0,'no measured adaptive release after warmup')
    return dict(samples=len(rows),measured=len(valid),early=hits,queue_limited=deferred,recovered=recovered)


def run(args):
    sky=args.sky
    wake=getattr(args,'wake',None)
    need(wake!='paired' or (not args.capture and args.blocks%4==0),'paired test requires complete stress cycles')
    need(not wake or (args.method=='A' and args.prepared and not
         (args.event or args.timeline or sky or args.first_stage)),'wake test requires fixed A and --prepared')
    first=sky or args.first_stage
    need(not args.first_stage or (args.event and not sky),'use --first-stage with --event and no --sky')
    need(not sky or (args.method=='Q' and not args.timeline),'sky needs Q without timeline')
    need(not args.capture or (len(args.method)==1 and not args.timeline),'invalid capture mode')
    order=camera.schedule(args.method,args.blocks)
    folder=app.run_dir(args.name,'smoke-runs')
    dll,pair=(profile.DLL,profile.PAIR) if args.timeline else (DLL,PAIR)
    base=smoke.prepare
    policy='first' if first else 'park'
    if wake:
        dll=OUT/'adaptive.dll'
        policy=wake
    if args.event:
        need(not args.timeline,'event build has no timestamp instrumentation')
        dll=OUT/'overlap.dll'
        if first:policy='first-park'

    def stage(*params):
        fx,prefix,env=base(*params)
        env.update(METAL_FG_EARLY_RECORD='1',METAL_FG_HANDOFF=policy)
        return fx,prefix,env

    with route(True),patch.object(smoke,'prepare',stage),patch.object(profile.sdk,'PAIR',pair),ExitStack() as stack:
        if args.prepared:
            stack.enter_context(patch.object(kcd,'PIN',PREPARED))
        if not args.verify and not getattr(args,'recover',False):
            need(not folder.exists(),'use a fresh name')
            if args.capture:
                capture(args.name,args.method,sky,args.dry_run,dll)
            else:
                if sky:
                    original=swap.lead.scene
                    stack.enter_context(patch.object(swap.lead,'scene',lambda *p,**kw:schedule_sky(original(*p,**kw))))
                stop=threading.Event()
                rows=[]
                worker=threading.Thread(target=sustain.sample,args=(folder,stop,rows))
                sample=not (args.dry_run or args.timeline)
                if sample:worker.start()
                try:
                    camera.stress_test(args.name,dll,pair,args.dry_run,4,args.method,
                                       timeline=args.timeline,blocks=args.blocks)
                finally:
                    if sample:
                        stop.set()
                        worker.join()
                        if folder.is_dir() and not folder.is_symlink():
                            with (folder/'agx.json').open('x') as out:json.dump(rows,out)
            if args.dry_run:return

        cfg=json.loads((folder/'check.json').read_text())
        env=cfg['environment']
        need(env['METAL_FG_HANDOFF']==policy and env['METAL_FG_EARLY_RECORD']=='1',
             'incorrect handoff or early recording')
        game=(folder/'game.log').read_text(errors='replace')
        trace=(folder/'dxgi.log').read_text()
        count=camera.COUNT if args.capture else len(order)*96
        verify_prepared(game,args.prepared)
        if sky:verify_sky(game,count)
        else:need('PREINPUT_SKY ' not in game,'unexpected pre-input sky')
        if policy!='first':sustain.verify_waits(trace,count,'park')
        if args.capture:
            with patch.object(swap,'DLL',dll):
                report=swap.measure(folder,args.method,4,'default',True)
            need(game.count('CLOUD_DRAW steps=56')==count and env['WF_CUBE_REPLAY']=='1','capture workload')
        else:
            report=check_run(folder,order,dll,args.timeline)
        recording=early.verify_trace(trace,True,count)
        adaptive=verify_adaptive(trace,count,wake=='adaptive',wake=='paired')
        if wake:
            report.update(wake=wake,adaptive=adaptive)
        if wake=='paired':
            points=swap.lead.analyze(folder,order,96,stress=True)['A']
            report['paired']=paired_results(points,args.blocks)
        report.update(prepared=args.prepared,sky=sky,signal=early.verify_stage(trace,first),
                      early=recording['submitted'])
        if args.capture:
            need(any(row[0]==report['triplet']['generated_id'] for row in recording['samples']),
                 'captured pair missed early FG submission')
        else:
            need(report['signal']['released']>0,'no Metal release after warmup')
        if args.verify:
            need(report==json.loads((folder/'overlap.json').read_text()),'report changed')
        else:
            with (folder/'overlap.json').open('x') as out:
                json.dump(report,out,indent=2)
                out.write('\n')
        print('Checked',count,'inputs and',count,'generated frames')
        for method,group in report.get('by_method',{}).items():
            print(method,{k:group['56'][k] for k in ('real_fps','dxgi_fps','stop','stop_p95','uniform_event_mean')})
        for variant,group in report.get('paired',{}).items():
            print(variant,{k:group['56'][k] for k in ('real_fps','dxgi_fps','stop','stop_p95','uniform_event_mean')})
        return report


def compare_images(names,wake=False):
    """Revalidate both captures, including the hashes of the packed RGBA data."""
    need(len(names)==len(set(names))==2,'need distinct control and trial captures')
    images=[]
    binaries=[]
    for tuned,name in enumerate(names):
        trial=bool(tuned)
        renderer=trial and not wake
        result=run(argparse.Namespace(name=name,method='Q' if renderer else 'A',blocks=4,
                   wake=('adaptive' if trial else 'park') if wake else None,
                   sky=renderer,event=renderer,prepared=trial or wake,first_stage=False,verify=True,dry_run=False,
                   capture=True,timeline=False))
        meta=result['triplet']
        need(all(meta.get(k+'_sha256') for k in ('clean_previous','previous','generated',
                 'clean_current','current')),'missing image hash')
        images.append((result['hashes']['scene_source'],meta))
        if wake:
            folder=app.run_dir(name,'smoke-runs')
            binaries.append(renderer_code(folder/'fixture'/'profile-cube.exe'))
    need(not wake or binaries[0]==binaries[1],'capture renderer changed')
    need(images[0]==images[1],'workload shader, capture metadata or pixels changed')
    return images[0][1]


def renderer_code(exe):
    """Compare the complete Cube PE except for the two linker timestamps."""
    data=exe.read_bytes()
    pe=int.from_bytes(data[60:64],'little')
    need(pe>0 and data[pe:pe+4]==b'PE\0\0','invalid Cube PE')
    stamp=data[pe+8:pe+12]
    # This fixture has a single 28-byte debug directory followed by CodeView.
    codeview=data.find(b'RSDS')
    need(codeview>=pe+52 and data.count(b'RSDS')==1 and
         data[codeview-24:codeview-20]==stamp and
         int.from_bytes(data[codeview-16:codeview-12],'little')==2 and
         int.from_bytes(data[codeview-4:codeview],'little')==codeview,'unexpected debug directory')
    return data[:pe+8]+data[pe+12:codeview-24]+data[codeview-20:]


def compare(names,blocks,first_stage=False,wake=False):
    """Pool equal samples by workload. Re-validate each run before pooling."""
    need(len(names)==len(set(names))==4,'need four distinct runs in ABBA order')
    pooled={'control':[],'candidate':[]}
    result=dict(order=names,runs={},blocks=blocks,inputs_per_block=96,
                measurement='Scripted view samples to DXGI observation, latency in milliseconds')
    common=None
    for name,key in zip(names,('control','candidate','candidate','control')):
        tuned=key=='candidate'
        sky=tuned and not first_stage and not wake
        method='Q' if sky else 'A'
        args=argparse.Namespace(name=name,method=method,blocks=blocks,sky=sky,first_stage=tuned and first_stage,
            wake=('adaptive' if tuned else 'park') if wake else None,
            event=not wake,prepared=tuned or wake,verify=True,dry_run=False,capture=False,timeline=False)
        report=run(args)
        folder=app.run_dir(name,'smoke-runs')
        identity={k:v for k,v in report['hashes'].items() if k!='scene'}
        if first_stage or wake:
            identity['renderer']=renderer_code(folder/'fixture'/'profile-cube.exe')
        if common is None:common=identity
        need(identity==common,'workload shader, DXGI or provider changed')
        result['runs'][name]=report
        pooled[key].extend(swap.lead.analyze(folder,method*blocks,96,stress=True)[method])
    result['pooled']={key:swap.workload(points) for key,points in pooled.items()}
    for group in result['pooled'].values():
        need(all(row['n']==86*blocks and row['stop_n']>0 for row in group.values()),'unequal sample counts')
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    reports=cli.add_mutually_exclusive_group()
    reports.add_argument('--compare',nargs=4,metavar=('A1','B1','B2','A2'))
    reports.add_argument('--images',nargs=2,metavar=('CONTROL','TRIAL'))
    cli.add_argument('--method',choices=('A','Q','AAQQ','QQAA'),default='A')
    cli.add_argument('--blocks',type=int,choices=range(2,33,2),default=4)
    cli.add_argument('--prepared',action='store_true')
    cli.add_argument('--wake',choices=('park','adaptive','paired'),
                     help='same prepared Metal build and renderer A, with adaptive.dll')
    cli.add_argument('--sky',action='store_true')
    cli.add_argument('--first-stage',action='store_true',
                     help='test first Metal event with an unchanged renderer, including in --compare')
    cli.add_argument('--event',action='store_true',help='use overlap.dll and wake on the selected Metal signal')
    trial=cli.add_mutually_exclusive_group()
    trial.add_argument('--timeline',action='store_true')
    trial.add_argument('--capture',action='store_true')
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument('--dry-run',action='store_true')
    mode.add_argument('--verify',action='store_true')
    mode.add_argument('--recover',action='store_true',
                      help='validate an already finished run and write its missing report without launching Cube')
    args=cli.parse_args()
    if args.compare or args.images:
        need(args.name=='report','use report with --compare or --images')
        need(not (args.images and args.first_stage),'--images requires the full renderer trial')
        need(not args.wake or (args.wake=='adaptive' and not args.first_stage),'use --wake adaptive for reports')
        result=(compare_images(args.images,bool(args.wake)) if args.images else
                compare(args.compare,args.blocks,args.first_stage,bool(args.wake))['pooled'])
        print(json.dumps(result,indent=2))
    elif args.name=='build':build()
    else:run(args)
