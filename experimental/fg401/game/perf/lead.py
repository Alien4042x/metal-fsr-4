"""Compare pending DXGI outputs when Cube reads the camera.

Use "lead.py NAME A2112A 144 --mouse" for horizontal input delivered to the
visible client or "--fixed" to replay motion and stops in Performance mode.
Output timestamps are counter observations, not physical scanout times.
For a hidden DXGI comparison, use the same async DLL with --dll and
--queue-mode 0/2/3/4. A retains the normal HUD order, Q presents before
the HUD fence wait, and Z omits the cloud draw in the normal order.
With --queue-mode 0, S and W finish the full sky draw before reading input.
W waits part of the preceding pair interval if two outputs are still pending.
"""
import argparse
import json
import math
from pathlib import Path
import re
import statistics as stats
import sys
import tempfile
from unittest.mock import patch

sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'fsr412'))
import kcd
import camera_input
import latency
import lite412
import pacing

fixture,smoke,app,need=kcd.fixture,kcd.smoke,kcd.app,kcd.need
# A: original submission order. G/D: only limit the queue to one/two.
# 1/2: same limits, submit camera-independent sky first, one HUD fence.
# R/S: present after submitting the HUD, before waiting for its completion.
# H: one output, early Present and no sky split. L/M: start the scene
# before the previous interpolated output only if its deadline expires.
# Q: like L with no gate in Cube. Z: like A without the synthetic sky.
# In A/Q/Z only the DXGI policy can hold inputs. S/W are renderer-side
# schedules. Don't add a second wait at Present when timing them.
METHODS='AGD12RSHLMQZW'
SKY='12RSW'
EARLY='RSHLMQW'
ORDERED='12RSHLMQW'
STEP=120000  # moving right, moving left, stopped. Independent of frame number.


def early_present_edits():
    return [
        (' void finish(){',' bool earlyPresent=false,skipCloud=false;\n void finish(bool presentNow=false){'),
        ('  need(WaitForSingleObject(event,10000)',r'''  if(presentNow){
   need(externalFg&&asyncHud&&list!=hudList&&HudProbe==HudLayout::separateList,"early present requires final HUD");
   const auto before=Clock::now();
   check(swap->Present(0,0),"early present");
   presentMs=elapsed(before,Clock::now())*1000;
   UINT count=0;check(swap->GetLastPresentCount(&count),"present count");
   printf("EARLY_PRESENT %u\n",count);
  }
  need(WaitForSingleObject(event,10000)'''),
        ('  finish();\n  if(asyncHud)puts','  finish(earlyPresent);\n  if(asyncHud)puts'),
        ('  const auto presentStart=Clock::now();check(externalFg?', '  if(!earlyPresent){const auto presentStart=Clock::now();check(externalFg?'),
        ('presentMs=elapsed(presentStart,Clock::now())*1000;lastAngle=angle;',
         'presentMs=elapsed(presentStart,Clock::now())*1000;}lastAngle=angle;'),
    ]


def scene(src,allow_empty=False,stress=False):
    src=camera_input.instrument(latency.instrument(src,0,0,48))
    edits=[
        ('option("CADENCE_SAMPLES",10,8,360)','option("CADENCE_SAMPLES",10,8,3072)'),
        ('static UINT W=',Path(__file__).with_name('mouse.hpp').read_text()+'\nstatic UINT W='),
        (src[src.index('s.earlySky=method'):src.index('latency.start(frames);')],
         f"""s.earlySky=std::strchr("{SKY}",method)!=nullptr;
   s.asyncHud=std::strchr("{ORDERED}",method)!=nullptr;
   s.earlyPresent=std::strchr("{EARLY}",method)!=nullptr;
   if(s.earlySky){{
    s.skyBeforeInput();
    if(method=='W')printf("SKY_DONE %u %lld\\n",frames,latency.now());
   }}
   """),
        (src[src.index('const char nextPolicy='):src.index('const auto copyStart=Clock::now();')],
         'latency.end(frames);'),
        *early_present_edits(),
        ('TranslateMessage(&msg);DispatchMessageW(&msg);',
         'if(Visible)mouse.receive(msg,window,canvas);TranslateMessage(&msg);DispatchMessageW(&msg);'),
        ('const auto cycle=latency.now();',r"""
   if(Visible && frames==5) {
    SetWindowTextW(window,L"Cube | Pohybuj mysi vodorovne uvnitr okna a kratce zastavuj");
    const auto wait=latency.now();
    while(!mouse.ready() && !stopRequested && latency.now()-wait<60000000)Sleep(10);
    need(mouse.ready(),"no mouse input inside Cube");
   }
   const auto cycle=latency.now();"""),
        ('latency.start(frames);',r'''
   s.skipCloud=method=='Z';
   const unsigned target=std::strchr("AQZ",method)?~0u:std::strchr("2SD",method)?2u:1u;
   const auto gate=latency.now();
   const bool allowTwo=method=='L'||method=='M'||method=='W';
   long long deadline=gate+200000;
   if(allowTwo && frames%FramesPerProfile>=2){
    const auto previous=latency.rows[frames-1].released;
    const auto period=previous-latency.rows[frames-2].released;
    if(period>=10000 && period<=70000){
     // Time spent on the sky counts toward the deadline. After a hitch,
     // release as soon as the lead drops to two instead of waiting longer.
     const auto delay=method=='W'?std::min(16500LL,period*55/100):period*(method=='L'?32:39)/100;
     deadline=previous+delay;
    }else if(method=='W')deadline=gate;
   }else if(method=='W'){
    deadline=gate;
   }
   unsigned count=0;
   for(;;){
    check(s.swap->GetLastPresentCount(&count),"input lead");
    need(count<=frames*2,"unexpected output count");
    if(frames*2-count<=target)break;
    const auto now=latency.now();
    need(now-gate<200000,"input wait timeout");
    if(allowTwo && frames*2-count==2 && now>=deadline)break;
    latency.pauseUntil(now+200);
   }
   float mouseX=0;
   if(Visible)mouseX=mouse.sample(latency,frames);
   else latency.start(frames);'''),
        ('const float x=replay?0.f:float(.35*std::sin(double(at)*.000002));',r'''
   const auto motionPhase=at%(3*120000LL);
   const float x=Visible?mouseX:replay?0.f:float(std::max(0LL,120000LL-std::abs(motionPhase-120000LL))*.000002);
   printf("INPUT_GATE %u %u %lld\n",frames,count,gate);'''),
        (r'printf("INPUT_SAMPLE %u %c %lld %lld %.9g %.9g\n",frames,method,cycle,at,x,s.prevX);',
         r'''char line[160];
   std::snprintf(line,sizeof(line),"INPUT_SAMPLE %u %c %lld %lld %.9g %.9g",frames,method,cycle,at,x,s.prevX);
   puts(line);'''),
    ]
    if allow_empty:
        edits.extend([
            ('if(!earlySky){list->DrawInstanced(3,1,0,0);}',
             'if(!earlySky&&!skipCloud){list->DrawInstanced(3,1,0,0);}'),
            (r'printf("CLOUD_DRAW steps=%u\n",48);',r'printf("CLOUD_DRAW steps=%u\n",skipCloud?0u:48u);')])
    if stress:
        need(not allow_empty,'stress test requires the full cloud draw')
        # Select the actual pipeline before skyBeforeInput as well as the
        # normal color pass. Both programs are created before frame zero.
        edits.extend([
            ('* cloudPSO=nullptr,','* baseCloud=nullptr,*denseCloud=nullptr,*cloudPSO=nullptr,'),
            ('keep(cloudPSO);','''keep(cloudPSO); baseCloud=cloudPSO;
   auto dense=shader("DenseCloudPS","ps_5_0");
   cloud.PS={dense->GetBufferPointer(),dense->GetBufferSize()};
   check(d->CreateGraphicsPipelineState(&cloud,IID_PPV_ARGS(&denseCloud)),"dense cloud background");
   keep(denseCloud);'''),
            ('   s.earlySky=std::strchr(','''   s.cloudPSO=(frames/block)%2?s.denseCloud:s.baseCloud;
   s.earlySky=std::strchr('''),
            (r'printf("CLOUD_DRAW steps=%u\n",48);',
             r'printf("CLOUD_DRAW steps=%u\n",cloudPSO==denseCloud?56u:48u);')])
    for old,new in edits:
        need(src.count(old)==1,'changed camera fixture '+old[:40])
        src=src.replace(old,new)
    return src


def q(values,p=.5):
    need(values and all(math.isfinite(x) for x in values),'empty or non-finite sample')
    return round(stats.median(values) if p==.5 else sorted(values)[math.ceil(len(values)*p)-1],3)


def trajectory(t):
    return max(0,STEP-abs(t%(3*STEP)-STEP))*.000002


def separate_hud(log):
    """Wine stdout and Apple HUD stderr share a file. Preserve both records."""
    split = re.compile(
        r'^(DLL_NATIVE_FRAME frame=)'
        r'(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ wine\[\d+:\d+\] metal-HUD: '
        r'\d+(?:,\d+\.\d+,\d+\.\d+){2,})\n'
        r'(\d+ gpu_ms=\d+\.\d+)$', re.MULTILINE)
    return split.sub(r'\2\n\1\3', log)


def check_draws(log,order,block,profiles,stress):
    draws=[s for s in log.splitlines() if s.startswith('CLOUD_DRAW ')]
    expected=[]
    for j,method in enumerate(order):
        steps=0 if method=='Z' else 56 if stress and j%2 else 48
        expected.extend([f'CLOUD_DRAW steps={steps}']*block)
    need(draws==expected*profiles,'unexpected cloud workload or draw order')


def analyze(folder,order,block,fg316=False,stress=False,pacing_mode='default'):
    need(order and set(order)<=set(METHODS) and block>=16,'invalid input schedule')
    n=block*len(order)
    log=fixture.separate_pinned(separate_hud((folder/'game.log').read_text(errors='replace')))
    manifest=json.loads((folder/'check.json').read_text())
    env=manifest['environment']
    need(env['WF_CUBE_SCHEDULE']==order and env['WF_CUBE_PRECISE']=='1'
         and 'WF_CUBE_REPLAY' not in env and 'WF_CUBE_LATE_INPUT' not in env,'wrong input policy')
    visible=manifest['visible']
    profiles=len(manifest['profiles'])
    expected=(smoke.KCD_PROFILES[0],) if profiles==1 else smoke.QUALITY_PROFILES
    need(manifest['profiles']==[list(p) for p in expected] and manifest['frames']==profiles*n
         and type(visible) is bool and env['WF_CUBE_VISIBLE']==str(int(visible))
         and (not visible or profiles==1),'invalid mouse profile')
    check_draws(log,order,block,profiles,stress)
    need(log.count('DLL_NATIVE_FRAME frame=')==n*profiles
         and log.count('model=4.1.2 lazy=1 verified=1')==profiles and (fg316 or 'FG401_ARCHIVE hits=182 misses=0 saved=0' in log),
         'wrong graph, workload or cache')
    if fg316:smoke.reference316(manifest,log)
    latency.pacing(log,env,pacing_mode)
    lite412.measure(log,expected,n)
    graph=app.sha(kcd.BASE/'matrix/graph.json')
    markers=[l for l in log.splitlines() if l.startswith('KCD_LITE ')]
    need(markers and all(f'model=FSR4L-i8 version=4.1.2 graph={graph} ' in line and
                         'display=3440x1440 passes=10 rcas=0.7000 ' in line for line in markers),
         'unexpected upscaler model or sharpness')
    phases=[line.split()[0] for line in log.splitlines() if line.startswith(('SKY_DONE ','INPUT_SAMPLE ','HUD_ORDERED ','EARLY_PRESENT '))]
    sky=iter(line.split() for line in log.splitlines() if line.startswith('SKY_DONE '))
    sequence=[]
    for mode in order:
        group=['SKY_DONE','INPUT_SAMPLE'] if mode=='W' else ['INPUT_SAMPLE']
        if mode in EARLY:group.append('EARLY_PRESENT')
        if mode in ORDERED:group.append('HUD_ORDERED')
        sequence.extend(group*block)
    need(phases==sequence*profiles,'unordered input, presentation or HUD fence')
    rows=smoke.rows(folder/'latency.csv',profiles*n)
    with patch.object(smoke,'QUALITY_PROFILES',manifest['profiles']):
        latency.summarize(rows,0,n)
    polls=pacing.observation(folder,rows)
    inputs=[l.split() for l in log.splitlines() if l.startswith('INPUT_SAMPLE ')]
    gates=[l.split() for l in log.splitlines() if l.startswith('INPUT_GATE ')]
    mouse=[list(map(int,l.split()[1:])) for l in log.splitlines() if l.startswith('CUBE_MOUSE ')]
    need(len(mouse)==(profiles*n if visible else 0),'missing mouse samples')
    need(len(inputs)==len(gates)==profiles*n,'missing inputs')
    seen=[int(row[k]) for row in rows for k in ('first','second')]
    results={m:[] for m in sorted(set(order))}
    early=[int(l.split()[1]) for l in log.splitlines() if l.startswith('EARLY_PRESENT ')]
    need(len(early)==sum(c in EARLY for c in order)*block*profiles,'missing early present')
    early=iter(early)
    prior=last_x=0
    for i,(r,s,g,obs) in enumerate(zip(rows,inputs,gates,polls)):
        _,idx,mode,cycle,at,x,prev=s
        _,j,c,gate=g
        cycle,at,c,gate=map(int,(cycle,at,c,gate))
        x,prev=map(float,(x,prev))
        need(i==int(j)==int(idx) and order[i%n//block]==mode and at==int(r['start'])
             and prior<=cycle<=gate<=at and (mode not in SKY or gate>cycle)
             and (abs(x)<=.81 if visible else abs(trajectory(at)-x)<1e-6)
             and abs(prev-(last_x if i%n else x))<1e-6,'invalid camera sample')
        last_x=x
        pending=2*i-c
        need(0<=pending and (not i or int(rows[i-1]['after'])<=c<=int(r['before']))
             and (mode in 'AQZ' or pending<=(2 if mode in '2SDLMW' else 1)),'lead violation')
        if mode=='W':
            _,frame,finished=next(sky)
            need(int(frame)==i and cycle<int(finished)<=gate,'sky did not finish before input')
            if pending==2 and i%n>=2:
                period=prior-int(rows[i-2]['released'])
                if 10000<=period<=70000:
                    need(at>=prior+min(16500,period*55//100),'sky input deadline not reached')
        if pending==2 and mode in 'LM':
            need(i%n>=2,'unprimed input deadline')
            period=prior-int(rows[i-2]['released'])
            need(10000<=period<=70000 and at>=prior+period*(32 if mode=='L' else 39)//100,
                 'input deadline not reached')
        post=next(early) if mode in EARLY else int(r['before'])
        need(c<=post<=int(r['before']),'wrong post count')
        if visible:
            frame,seq,stamp=mouse[i]
            need(frame==i and seq>=0 and stamp<=at and (seq or stamp==x==0)
                 and (i<5 or seq>=4),'invalid mouse sample')
            if i:
                old_seq,old_stamp=mouse[i-1][1:]
                if seq==old_seq:
                    need(stamp==old_stamp and x==prev,'mouse changed without motion')
                else:
                    need(seq>old_seq and (not old_seq or stamp>=old_stamp),'mouse event out of order')
        prior=int(r['released'])
        if i//n not in (0,4) or not 8<=i%block<block-2:continue
        a,b=seen[2*i:2*i+2]
        last=int(rows[i-1]['start'])
        need(last<at<=a<=b and b>seen[2*i-1],'bad observation order')
        point=dict(i=i,lead=pending,post=2*i+2-post,wait=(at-gate)/1000,
                   first=(a-at)/1000,real=(b-at)/1000,period=(at-last)/1000,
                   out=(b-seen[2*i-1])/1000,worst=max(b-a,a-seen[2*i-1])/1000,
                   merged=b==a or a==seen[2*i-1],
                   poll=max(int(obs['q'+k])+int(obs['gap'+k]) for k in ('1','2'))/1000)
        # An event belongs to the first camera sample that could have seen it.
        # Include the time spent waiting for that sample, not just GPU latency.
        if visible:
            if seq>mouse[i-1][1] and last<=stamp<=at and abs(x-float(inputs[i-1][-2]))>1e-6:
                point['move']=(b-stamp)/1000
                point['first_move']=(a-stamp)/1000
                point['input_wait']=(at-stamp)/1000
                # A stop is the final move before >=100 ms at the same X.
                # Require a later move too, to exclude the edge of the run.
                k=i+1
                while k<len(mouse) and mouse[k][1]==seq:k+=1
                if k<len(mouse) and int(rows[k-1]['start'])-stamp>=100000:
                    point['stop']=point['move']
        for event,offset in ([] if visible else [('reverse',STEP),('stop',2*STEP)]):
            tick=(at-offset)//(3*STEP)*(3*STEP)+offset
            if last<tick<=at:
                need(at-tick<STEP and tick-last<STEP,'missed trajectory phase')
                point[event]=(b-tick)/1000
                point[event+'_wait']=(at-tick)/1000
        results[mode].append(point)
    if visible:
        need(all(sum('move' in p for p in group)>=5 for group in results.values()),
             'not enough changed mouse samples for each policy')
    return results


def describe(points):
    def values(k):return [r[k] for r in points if k in r]
    need(len(points)>0 and sum(values('merged'))<len(points)*.05 and q(values('poll'),.95)<=4,
         'unresolved DXGI samples')
    out=dict(n=len(points),real_fps=round(1000/stats.mean(values('period')),2),
             dxgi_fps=round(2000/stats.mean(values('out')),2),p95_gap=q(values('worst'),.95),
             p95_poll=q(values('poll'),.95),merged=sum(values('merged')),
             within_one=sum(v<=1 for v in values('lead')),
             over_two=sum(v>2 for v in values('lead')))
    # Model input arriving uniformly in time. Weight long sample intervals
    # proportionally so a scripted stop lining up with a frame cannot bias it.
    out['uniform_event_mean']=round(sum(p['period']*(p['real']+p['period']/2)
                                        for p in points)/sum(values('period')),3)
    for key in ('lead','post','wait','first','real','stop','reverse','move','first_move','input_wait'):
        xs=values(key)
        out[key]=q(xs) if xs else None
        if key in ('stop','reverse','real','move'):
            out[key+'_n']=len(xs)
            out[key+'_p95']=q(xs,.95) if xs else None
    return out


def check_policy(trace,mode):
    policies=re.findall(r'\bINPUT_POLICY\b.*',trace)
    expected={0:[],2:['INPUT_POLICY enabled=2 target_lead=2 divisor=7 cap_us=5000'],
              3:['INPUT_POLICY enabled=3 target_lead=2 fraction=32 cap_us=20000'],
              4:['INPUT_POLICY enabled=4 target_lead=2 handoff=metal cap_us=20000']}
    need(mode in expected and policies==expected[mode] and 'INPUT_PACE skip' not in trace and
         re.search(r'\bUI_REFERENCE recorded=2\b',trace),'missing UI correction or wrong queue policy')
    if mode:
        waits=re.findall(r'INPUT_PACE id=\d+ before=(\d+) after=(\d+) wait_us=(\d+)\b',trace)
        need(any(int(a)>=(2 if mode in (3,4) else 3) and int(b)<=int(a) and int(t)>=1000 for a,b,t in waits),
             'no queue waits recorded')
        if mode==4:
            marks=re.findall(r'\bINPUT_HANDOFF id=(\d+) value=([1-9]\d*) released=([01])$',trace,re.M)
            need(len(marks)==trace.count('INPUT_HANDOFF') and
                 len(set(i for i,_,_ in marks))==len(marks) and
                 not re.search(r'\b(?:ERROR|ASYNC_FALLBACK)\b',trace),'invalid Metal handoff')
            releases={i for i,_,hit in marks if hit=='1'}
            events=re.findall(r'\bINPUT_PACE id=(\d+) before=\d+ after=2 wait_us=(\d+) budget_us=(\d+) cap_us=(\d+)$',trace,re.M)
            need(releases and releases<={i for i,t,b,c in events if int(t)<int(b)<=int(c)},'missing Metal handoff')
    else:
        need('INPUT_PACE ' not in trace,'unexpected queue wait')


def transfer_mode(folder, timeline):
    loader = b'TRANSFER_STAMP seq=' in (folder/app.probe.LOADER).read_bytes()
    native = b'TRANSFER_METAL seq=' in (folder/'native.dylib').read_bytes()
    need(loader==native and (not loader or timeline),
         'transfer stamps require a matched pair and --gpu-timeline')
    return loader


def run(name,order,block,dry,mouse=False,fixed=False,fg316=False,queue_mode=None,dll=None,stress=False,gpu_timeline=False,pacing_mode='default'):
    if gpu_timeline:
        need(stress and set(order) in ({'A'},{'Q'}) and queue_mode in (3,4) and dll is not None,
             'GPU timeline requires A or Q stress and async DXGI mode 3 or 4')
    if stress:
        need(queue_mode is not None and (len(set(order))==1 or order in ('AAQQ','QQAA'))
             and 'Z' not in order and len(order)%2==0,
             'stress needs matched 48/56 blocks and --queue-mode')
    if queue_mode is not None or dll is not None:
        allowed='AQZSW' if queue_mode==0 else 'AQZ'
        need(queue_mode in (0,2,3,4) and dll is not None and not fg316 and not mouse
             and set(order)<=set(allowed),'queue comparison needs --queue-mode, --dll and '+allowed)
        fixed=True
        dll=Path(dll).resolve(strict=True)
        need((b'COMPUTE_CLOCK hr=' in dll.read_bytes())==gpu_timeline,
             'use --gpu-timeline only with the WF_FG401_QUEUE_STAMPS async build')
    else:
        dll=kcd.DLL
    need(not fg316 or (fixed and not mouse),'FG 3.1.6 reference requires --fixed without --mouse')
    fixed=fixed or mouse
    need(order and len(order)<=32 and set(order)<=set(METHODS) and block>=16 and len(order)*block<=(3072 if fixed else 360),
         'invalid camera order or block length')
    folder=app.run_dir(name,'smoke-runs')
    transfers=transfer_mode(kcd.TARGET,gpu_timeline)
    prepare=smoke.prepare
    def stage(*args):
        fx,prefix,env=prepare(*args)
        if pacing_mode!='default':
            need(pacing_mode in ('even','set-a','set-b','fence') and not fg316,'invalid pacing test')
            env['METAL_FG_AMD_PACING']=pacing_mode
        env.update(WF_CUBE_PRECISE='1',WF_CUBE_SCHEDULE=order,WF_CUBE_VISIBLE=str(int(mouse)))
        if queue_mode is not None:
            env.update(METAL_FG401_UI_CORRECTION='1',METAL_FG401_LATENCY=str(queue_mode))
        if fg316:
            env.update(METAL_FG401_GAME='0',MLFG_UPGRADE='0')
        shader=fx/'scene_ffx_gamepath.hlsl'
        need(not shader.is_symlink() and shader.stat().st_nlink==1,'private shader required')
        clouds=Path(__file__).with_name('clouds.hlsl').read_text()
        with shader.open('a') as f:
            f.write('\n#define CLOUD_STEPS 48\n'+clouds)
            if stress:
                need(clouds.count('float4 CloudPS(')==1,'cloud entry changed')
                dense=clouds[clouds.index('float4 CloudPS('):].replace('CloudPS(', 'DenseCloudPS(')
                f.write('\n#undef CLOUD_STEPS\n#define CLOUD_STEPS 56\n'+dense)
        return fx,prefix,env
    profiles=(smoke.KCD_PROFILES[0],) if fixed else smoke.QUALITY_PROFILES
    transform=(lambda src: scene(src,True)) if 'Z' in order else scene
    if stress:
        transform=lambda src: scene(src,stress=True)
    if gpu_timeline:
        import gpu_timeline as timeline
        transform=lambda src: timeline.instrument(scene(src,stress=True),separate=True)
    with patch.object(smoke,'QUALITY_PROFILES',profiles),patch.object(smoke,'prepare',stage),kcd.lite_fixture(block*len(order),transform):
        args=[name,'--dll',str(dll),'--pinned',str(kcd.PIN),'--archive',str(kcd.ARC)]
        if not fg316:
            fixture.main(args+(['--dry-run'] if dry else []))
        elif dry:
            with tempfile.TemporaryDirectory(dir=app.BASE,prefix='dry-ref-') as tmp:
                fixture.launch(Path(tmp),kcd.DLL,kcd.PIN,True,False,False,kcd.ARC)
        else:
            fixture.launch(folder,kcd.DLL,kcd.PIN,False,False,False,kcd.ARC)
            smoke.verify(folder,kcd=True,quality=True,fg316=True)
    if dry:return
    if queue_mode is not None:
        manifest=json.loads((folder/'check.json').read_text())
        env=manifest['environment']
        need(manifest['dxgi']==app.sha(dll) and env['METAL_FG401_UI_CORRECTION']=='1' and
             env['METAL_FG401_LATENCY']==str(queue_mode),'wrong DXGI or settings')
        check_policy((folder/'dxgi.log').read_text(),queue_mode)
    points=analyze(folder,order,block,fg316,stress,pacing_mode)
    summary={m:describe(p) for m,p in points.items()}
    result=dict(order=order,block=block,fg='3.1.6' if fg316 else smoke.ML_VERSION,summary=summary)
    if stress:
        grouped={method:{str(steps):describe([p for p in samples if (p['i']//block)%2==j])
                         for j,steps in enumerate((48,56))} for method,samples in points.items()}
        result['by_steps']=grouped[order[0]] if len(grouped)==1 else grouped
    if queue_mode is not None:result.update(queue_mode=queue_mode,dxgi=manifest['dxgi'])
    if gpu_timeline:
        game=separate_hud((folder/'game.log').read_text(errors='replace'))
        trace=(folder/'dxgi.log').read_text()
        need(game.count('TRANSFER_SEPARATE scene=1')==1,'missing scene boundary')
        result['gpu_intervals_ms']=timeline.analyze(game,trace,block*len(order),block)
        if transfers:
            import transfer_timeline
            result['transfer_ms']=transfer_timeline.summarize(game,trace,block*len(order),block)
    (folder/'lead.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(summary))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('order')
    cli.add_argument('block',type=int)
    cli.add_argument('--dry-run',action='store_true')
    cli.add_argument('--mouse',action='store_true',help='show Cube and use client-area mouse motion')
    cli.add_argument('--fixed',action='store_true',help='Performance profile only')
    cli.add_argument('--queue-mode',type=int,choices=(0,2,3,4),help='hidden A/Q/Z with UI correction. Use 0 for S/W')
    cli.add_argument('--dll',type=Path,help='async test DXGI for --queue-mode')
    cli.add_argument('--stress',action='store_true',help='alternate 48/56 cloud steps on successive blocks of the same method')
    cli.add_argument('--gpu-timeline',action='store_true',help='separate diagnostic run with timestamp queries on both queues')
    cli.add_argument('--pair',type=Path,help='private 4.1.2 loader and native.dylib directory from build_cube.py --kcd --out')
    cli.add_argument('--fg316',action='store_true',help='compare the original 3.1.6 generator with the same 4.1.2 upscaler')
    args=cli.parse_args()
    with patch.object(kcd,'TARGET',args.pair.resolve(strict=True) if args.pair else kcd.TARGET):
        run(args.name,args.order,args.block,args.dry_run,args.mouse,args.fixed,args.fg316,args.queue_mode,args.dll,args.stress,args.gpu_timeline)
