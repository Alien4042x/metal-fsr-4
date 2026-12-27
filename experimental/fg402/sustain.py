"""Sustained hidden Cube. Compare equal 96-frame blocks within a single process."""
import argparse
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from unittest.mock import patch

sys.dont_write_bytecode=True
import early
from early import app, camera, need, PAIR, route, smoke, swap


def counters(data):
    busy=re.search(r'"Device Utilization %"=(\d+)',data)
    clients={}
    for entry in data.split('+-o ')[1:]:
        ident=re.search(r', id (0x[\da-f]+),',entry)
        name=re.search(r'"IOUserClientCreator" = "pid \d+, ([^"]+)"',entry)
        times=re.findall(r'"accumulatedGPUTime"=(\d+)',entry)
        if ident and name and times:
            clients[ident[1]]=(name[1]=='WindowServer',sum(map(int,times)))
    need(busy and any(w for w,_ in clients.values()),'no AGX counters')
    return int(busy[1]),clients


def last_complete(path):
    # The trace is buffered. This is a progress marker, not a GPU timestamp.
    if not path.is_file():return None
    with path.open('rb') as f:
        f.seek(max(0,f.seek(0,2)-2048))
        for row in reversed(f.read().split(b'\n')[:-1]):
            fields=row.split(b',')
            if len(fields)==17 and fields[0].isdigit() and fields[6].isdigit():
                return int(fields[6])
    return None


def sample(folder,stop,rows):
    previous=None
    start=time.monotonic()
    while not stop.is_set():
        try:
            data=subprocess.check_output(['ioreg','-r','-c','AGXAccelerator','-d','2','-l','-w0'],
                                         text=True,errors='replace',timeout=3)
            busy,current=counters(data)
            now=time.monotonic()
            frame=last_complete(folder/'cadence.csv')
            if previous:
                t,old=previous
                stable={k:(ws,(v-old[k][1])/(now-t)/1e6) for k,(ws,v) in current.items()
                        if k in old and old[k][0]==ws and v>=old[k][1]}
                window=[d for ws,d in stable.values() if ws]
                others=[d for ws,d in stable.values() if not ws]
                rows.append(dict(sec=round(now-start,3),frame=frame,busy=busy,
                                 window_ms_s=round(sum(window),2) if window else None,
                                 largest_other_ms_s=round(max(others),2) if others else None))
            previous=now,current
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            rows.append(dict(error=type(exc).__name__))
            previous=None
        stop.wait(1)


def policy(i):
    return ('ABC','BCA','CAB','CBA','ACB','BAC')[(i//192)%6][(i//32)%3]


def verify_waits(trace,count,mode):
    marks=re.findall(r' INPUT_PARK id=(\d+) policy=([ABC]) blocked_us=(\d+) wait_us=(\d+)$',trace,re.M)
    need(len(marks)==trace.count(' INPUT_PARK '),'malformed park record')
    expected=[] if mode=='last' else list(range(16,count,32))
    need([int(i) for i,*_ in marks]==expected,'missing park records')
    blocked={}
    for i,selected,us,wait in marks:
        target=policy(int(i)-1) if mode=='cycle' else {'park':'B','near':'C'}[mode]
        need(selected==target and 0<=int(us)<=int(wait) and (target!='A' or int(us)==0),'incorrect pacing')
        blocked.setdefault(selected,[]).append(int(us)/1000)
    need(all(max(v)>0 for k,v in blocked.items() if k!='A'),'no event waits')
    return blocked


def compare(points):
    # Equal-sized interiors. Discard eight warmup inputs at each switch
    # and two at the end, including at the renderer workload boundaries.
    groups={key:[] for key in 'ABC'}
    for p in points:
        if 8<=p['i']%32<30:
            groups[policy(p['i'])].append(p)
    need(len(points)%172==0 and all(len(v)==len(points)//86*22 for v in groups.values()),
         'unequal trial windows')
    return {k:swap.workload(v) for k,v in groups.items()}


def desktop(rows,blocks):
    # Match the most recently flushed input to its block. Exclude startup
    # and samples taken after the last input, including teardown.
    by_block=[[] for _ in blocks]
    last=0
    for row in rows:
        frame=row.get('frame')
        if frame is None:continue
        need(last<=frame<=96*len(blocks) and frame>0,'bad cadence marker')
        last=frame
        if frame==96*len(blocks) or row.get('window_ms_s') is None:continue
        need(0<=row['busy']<=100 and row['window_ms_s']>=0,'bad AGX sample')
        by_block[(frame-1)//96].append(row)
    for block,group in zip(blocks,by_block):
        block['agx_samples']=len(group)
        for key in ('window_ms_s','busy'):
            block[key]=round(statistics.mean(row[key] for row in group),3) if group else None
    result={'read_errors':sum('error' in row for row in rows)}
    for phase in ('48','56'):
        paired=[(r['window_ms_s'],r['dxgi_fps']) for r in blocks
                if r['agx_samples']>=2 and str(r['steps'])==phase and r['dxgi_fps'] is not None]
        r=None
        if len(paired)>=4:
            x,y=zip(*paired)
            if len(set(x))>1 and len(set(y))>1:r=round(statistics.correlation(x,y),3)
        result[phase]=dict(pairs=len(paired),pearson_r=r)
    return result


def summarize(folder,blocks,dll,mode='last'):
    count=blocks*96
    hashes=swap.verify_run(folder,True,dll,count,4)
    camera.verify_stress(folder,blocks=blocks)
    trace=(folder/'dxgi.log').read_text()
    submitted=early.verify_trace(trace,True,count)['submitted']
    early.verify_stage(trace,False)
    env=json.loads((folder/'check.json').read_text())['environment']
    need(env['METAL_FG_HANDOFF']==mode and env['METAL_FG_EARLY_RECORD']=='1','wrong handoff')
    blocked=verify_waits(trace,count,mode)
    swap.lead.check_policy(trace,4)
    game=(folder/'game.log').read_text(errors='replace')
    info=swap.inventory(game)
    need(info['providers'][info['active']]=='3.1.7' and 'SWAP_WAITABLE ' not in game,'wrong swapchain')
    need(re.findall(r'BACKEND_DRAIN phase=0 hr=00000000 count=(\d+) stats_hr=00000000 stats_count=(\d+) ',game)
         ==[(str(count*2),str(count*2))],'incomplete DXGI drain')
    points=swap.lead.analyze(folder,'A'*blocks,96,stress=True)['A']
    frames=smoke.rows(folder/'frames.csv',count)
    need(all(int(f['frame'])==i and int(f['context_creates'])==1 and int(f['context_destroys'])==0 and
             int(f['reset'])==int(i==0) for i,f in enumerate(frames)),'unexpected reset or context switch')
    scaler=re.findall(r'DLL_NATIVE_FRAME frame=(\d+) gpu_ms=([\d.]+)',game)
    need([int(i) for i,_ in scaler]==list(range(1,count+1)) and all(float(t)>0 for _,t in scaler),
         'missing scaler timings')
    fg=re.findall(r' DONE sequence=(\d+) frame=(\d+) metal=182 dx12=9 shared=1 gpu_ms=([\d.]+)',trace)
    need(len(fg)==trace.count(' DONE sequence=') and [int(n) for n,_,_ in fg]==[*range(1,6),*range(60,count+1,60)]
         and all(int(n)==int(i)+1 and float(ms)>0 for n,i,ms in fg),'invalid FG samples')
    windows=[]
    for b in range(blocks):
        group=[p for p in points if p['i']//96==b]
        ids=[p['i'] for p in group]
        row=swap.lead.describe(group)
        row.update(block=b,steps=(48,56)[b%2],time_s=float(frames[ids[-1]]['elapsed_s']))
        for key in ('encode_ms','present_ms','submit_wait_ms','reuse_wait_ms'):
            row[key]=statistics.median(float(frames[i][key]) for i in ids)
        row['upscale_ms']=statistics.median(float(scaler[i][1]) for i in ids)
        row['fg_samples_ms']=[float(ms) for _,i,ms in fg if int(i)//96==b and int(i)>=8]
        windows.append(row)
    return dict(blocks=windows,by_steps=swap.workload(points),hashes=hashes,blocked_ms=blocked,
                originals=count,generated=count,early_submissions=submitted,apple_hud_requested=env['MTL_HUD_ENABLED']=='1',
                comparison=compare(points) if mode=='cycle' else {})


def run(args):
    prepare=smoke.prepare
    folder=app.run_dir(args.name,'smoke-runs')
    def stage(*params):
        fx,prefix,env=prepare(*params)
        env.update(METAL_FG_EARLY_RECORD='1',METAL_FG_HANDOFF=args.handoff)
        if args.no_apple_hud:
            env.update(MTL_HUD_ENABLED='0',MTL_HUD_LOG_ENABLED='0')
        return fx,prefix,env
    dll=early.DLL if args.handoff=='last' else early.OUT/'sustain.dll'
    with route(True),patch.object(smoke,'prepare',stage):
        if not args.verify:
            need(not folder.exists(),'run already exists')
            stop=threading.Event()
            rows=[]
            worker=threading.Thread(target=sample,args=(folder,stop,rows))
            if not args.dry_run:worker.start()
            try:
                camera.stress_test(args.name,dll,PAIR,args.dry_run,4,blocks=args.blocks)
            finally:
                if not args.dry_run:
                    stop.set()
                    worker.join()
                    if folder.is_dir() and not folder.is_symlink():
                        with (folder/'agx.json').open('x') as out:
                            out.write(json.dumps(rows,indent=2)+'\n')
        if args.dry_run:return
        env=json.loads((folder/'check.json').read_text())['environment']
        need(all(env[key]==str(int(not args.no_apple_hud)) for key in ('MTL_HUD_ENABLED','MTL_HUD_LOG_ENABLED')),
             'unexpected HUD configuration')
        report=summarize(folder,args.blocks,dll,args.handoff)
        report['desktop']=desktop(json.loads((folder/'agx.json').read_text()),report['blocks'])
        (folder/'sustain.json').write_text(json.dumps(report,indent=2)+'\n')
        for r in report['blocks']:
            print(r['block'],r['steps'],r['dxgi_fps'],r['stop'],r['upscale_ms'],r['fg_samples_ms'])
        print('WindowServer vs DXGI',report['desktop'])
        for method,group in report['comparison'].items():
            print(method,{k:group['56'][k] for k in ('real_fps','dxgi_fps','stop','stop_p95','uniform_event_mean')})


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--handoff',choices=('last','park','near','cycle'),default='last')
    cli.add_argument('--no-apple-hud',action='store_true')
    cli.add_argument('--blocks',type=int,choices=range(2,33,2),default=24)
    mode=cli.add_mutually_exclusive_group()
    mode.add_argument('--dry-run',action='store_true')
    mode.add_argument('--verify',action='store_true')
    run(cli.parse_args())
