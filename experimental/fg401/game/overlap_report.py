"""Verify matching delivered output and instrumented queue intervals before comparing timings."""
import csv
import json
import math
from pathlib import Path
import re
from statistics import median, mean

ORDER = ('off','standard','exact','exact','standard','off')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def markers(trace, token):
    return [dict(pair.split('=',1) for pair in line.split(' '+token+' ',1)[1].split())
            for line in trace.splitlines() if ' '+token+' ' in line]


def read_csv(path):
    with path.open(newline='') as fp:
        return list(csv.DictReader(fp))


def generation_interval(record, split):
    require(record['seq']==split['seq'] and record['id']==split['id'], 'FG record ID mismatch')
    pre,dispatch,recorded=map(int,(record['prepare'],record['dispatch'],record['recorded']))
    begin,end=int(split['begin']),int(split['end'])
    require(0<pre<=dispatch<=recorded<=begin<end, 'invalid SDK interval')
    # These are latencies. They can span unrelated work, including the
    # previous frame on the worker, so don't add them to the render time.
    return dict(fg_full=(end-pre)/1000, fg_dispatch=(end-dispatch)/1000,
                prepare_gap=(dispatch-pre)/1000, record=(recorded-dispatch)/1000)


def timings(path, count, compute, pipeline=False, full=False):
    size = len(ORDER)*count
    frames = read_csv(path/'frames.csv')
    cadence = read_csv(path/'cadence.csv')
    trace = (path/'dxgi.log').read_text()
    log = (path/'game.log').read_text(errors='replace')
    # Metal startup can interleave individual native stderr records with Wine
    # stdout. Remove only complete, separately terminated pipeline messages.
    log = re.sub(r'TAIL_PIPELINE pso=\d+ width=\d+\n','',log)
    split = markers(trace, 'SPLIT')
    records = markers(trace, 'BENCH_RECORD')
    if full or records:
        require(len(records)==4*count,'missing SDK intervals')
    present = markers(trace, 'BENCH_PRESENT')
    tasks = markers(trace, 'WORKER')
    reaps = markers(trace, 'REAP')
    require(len(tasks)==len(reaps)==(2*count if pipeline else 0), 'missing or unexpected worker task')
    renders = re.findall(r'DLL_NATIVE_FRAME frame=(\d+) gpu_ms=([\d.]+)', log)
    require(8 <= count <= 360 and len(frames)==len(cadence)==len(renders)==len(present)==size, 'incomplete frame data')
    require(len(split)==4*count and ' ERROR ' not in trace and 'FG_GAME_FALLBACK' not in log and
            'FAIL direct_ffx_cube' not in log and f'PASS direct_ffx_cube frames={size} captures=0' in log, 'incomplete FG run')
    require(f'BENCH sdk_async={int(compute)}' in trace and f'FG_SCHEDULING async={int(compute)}' in log and
            'FG401_VERIFIED id=f600000081000001 name=4.0.1' in log and
            'CONTEXT version=4.0.1 id=f600000081000001 shaders=78 mode=fast' in trace and
            'metal=182 dx12=9 shared=1' in trace, 'provider or graph')
    require(log.count('variant=v07_i8_performance render=1720x720 output=3440x1440 reset=1')==6 and
            log.count('render=1720x720 near=0.05 far=8000 fov=0.857033 scale=0')==size,
            'unexpected model or projection')
    result=[]
    seq=0
    for i,(f,c,p,(step,gpu)) in enumerate(zip(frames,cadence,present,renders)):
        phase,local=divmod(i,count)
        name=ORDER[phase]
        mode={'off':0,'standard':1,'exact':2}[name]
        require(int(p['mode'])==mode and int(p['end'])>=int(p['begin']),f'wrong mode {i}')
        require([int(f[k]) for k in ('frame','backend','fsr4_dispatches','original_dispatches','outstanding','reset',
                'context_creates','context_destroys')]==[i,4,local+1,0,0,int(local==0),phase+1,phase] and
                int(step)==local+1 and float(gpu)>0 and float(f['angle'])==float(frames[local]['angle']),f'upscaler or angle {i}')
        seq+=int(mode!=0)
        require([int(c[k]) for k in ('game_ok','generated','captured','queue_copies','missing','failures','other_status',
                'width','height','render_width','render_height')]==[i+1,seq,seq,seq,0,0,0,3440,1440,1720,720] and
                int(f['generated_callbacks'])==seq and c['mode']==('amd401' if phase else 'idle'),f'capture or delivery {i}')
        if local==count-1:
            n=i+1+seq
            require(log.count(f'BACKEND_DRAIN phase={phase} hr=00000000 count={n} stats_hr=00000000 stats_count={n} ')==1,
                    f'presentation counter {phase}')
        v=dict(frame=i,phase=phase,local=local,mode=name,wall=float(f['wall_frame_ms']),
               present=float(f['present_ms']),fsr_gpu=float(gpu),encode=float(f['encode_ms']),
               submit=float(f['submit_wait_ms']),reuse=float(f['reuse_wait_ms']))
        require(all(math.isfinite(v[k]) and v[k]>=0 for k in ('wall','present','fsr_gpu','encode','submit','reuse'))
                and v['wall']>0 and v['fsr_gpu']>0, f'invalid frame time {i}')
        if mode:
            s=split[seq-1]
            if records:
                v.update(generation_interval(records[seq-1],s))
            require(int(s['seq'])==seq and int(s['mode'])==mode and int(s['lists'])==1,
                    f'split order {seq}')
            for field in ('prior','head','metal1','mid','metal2','tail','drain','fence','gpu1','gpu2','total'):
                v[field]=float(s[field])
                require(math.isfinite(v[field]) and v[field]>=0, f'time {field}')
            v['gpu']=v['gpu1']+v['gpu2']
            if records:
                # Compute the residual per sample. This includes other GPU
                # work and scheduling. It is not a measure of idle CPU time.
                v['outside_metal']=v['fg_full']-v['gpu']
                require(v['outside_metal']>=0, 'Metal outside the FG interval')
            v['tail_wait']=v['drain']+v['fence']
            require(v['gpu1']>0 and v['gpu2']>0 and
                    abs(v['total']-(int(s['end'])-int(s['begin']))/1000)<.01, 'invalid timing')
            v['same_tid']=int(s['tid']==p['tid'])
            v['same_queue']=int(s['same'])
            v['queue_type']=int(s['type'])
            v['in_present']=int(int(p['begin'])<=int(s['begin'])<=int(s['end'])<=int(p['end']))
            v['present_other']=v['present']-v['total'] if v['in_present'] else None
            if pipeline and mode==2:
                j=seq-count-1
                task,reap=tasks[j],reaps[j]
                require(int(task['seq'])==int(reap['seq'])==seq and not v['same_tid'] and
                        int(p['begin'])<=int(s['begin'])<=int(task['posted'])<=int(p['end']) and
                        int(task['posted'])<=int(task['first'])<=int(task['second'])<=int(s['end']),
                        f'invalid worker order {i}')
                v['after_present']=max(0,(int(s['end'])-int(p['end']))/1000)
                v['reap']=float(reap['wait_ms'])
                v['submit_worker']=(int(task['posted'])-int(s['begin']))/1000
                next_present=int(present[i+1]['begin'])
                v['during_next_frame']=max(0,min(next_present,int(s['end']))-int(p['end']))/1000
                v['mode']='worker'
        result.append(v)
    return result


def presentation(path, rows, warm):
    """Measure completed presents in each stable block, without counting in-flight frames."""
    cadence=read_csv(path/'cadence.csv')
    require(len(cadence)==len(rows),'cadence length')
    totals={}
    for phase in range(len(ORDER)):
        block=[r for r in rows if r['phase']==phase and r['local']>=warm]
        require(bool(block),'empty interval')
        name=block[0]['mode']
        samples=[cadence[r['frame']] for r in block if cadence[r['frame']]['dxgi_hr']]
        if len(samples)<2:
            return None
        for c in samples:
            require(c['dxgi_hr']==c['stats_hr']=='00000000' and c['dxgi_count'].isdigit()
                    and c['stats_count'].isdigit(), 'missing DXGI status')
        for a,b in zip(samples,samples[1:]):
            def delta(key):
                return int(b[key])-int(a[key])
            require(delta('time_us')>0 and delta('dxgi_count')>0 and
                    abs(delta('dxgi_count')-delta('stats_count'))<=2 and
                    abs(delta('dxgi_count')-delta('game_ok')-delta('generated'))<=2,
                    'DXGI or callback drift')
            acc=totals.setdefault(name,dict.fromkeys(('time_us','dxgi_count','stats_count','game_ok','generated'),0))
            for key in acc:
                acc[key]+=delta(key)
    for acc in totals.values():
        acc['dxgi_fps']=round(acc['dxgi_count']*1e6/acc['time_us'],3)
        acc['real_fps']=round(acc['game_ok']*1e6/acc['time_us'],3)
    return totals


def summarize(rows, warm):
    def group(part):
        sample=[r for r in part if r['local']>=warm]
        require(len(sample)>0, 'no warm samples')
        out={'n':len(sample),'fps':round(1000/mean(r['wall'] for r in sample),3)}
        out['p95_wall']=round(sorted(r['wall'] for r in sample)[math.ceil(.95*len(sample))-1],4)
        for field in ('total','fg_full','gpu'):
            if field in sample[0]:
                out['min_'+field]=min(r[field] for r in sample)
                out['p95_'+field]=round(sorted(r[field] for r in sample)[math.ceil(.95*len(sample))-1],5)
                out['under10_'+field]=sum(r[field]<10 for r in sample)
        for k in sample[0]:
            if k in ('frame','phase','local','mode'):continue
            if k in ('same_tid','same_queue','queue_type','in_present'):
                out[k]={str(v):sum(r[k]==v for r in sample) for v in set(r[k] for r in sample)}
            elif all(r[k] is not None for r in sample):
                out[k]=round(median(r[k] for r in sample),5)
        return out
    return dict(trim_per_block=warm,blocks=[group([r for r in rows if r['phase']==i]) for i in range(len(ORDER))],
                modes={m:group([r for r in rows if r['mode']==m]) for m in dict.fromkeys(r['mode'] for r in rows)})


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--compute',action='store_true')
    parser.add_argument('--pipeline',action='store_true')
    parser.add_argument('--full',action='store_true',help='Require PrepareV2 through final fence timing')
    parser.add_argument('--count',type=int,default=144)
    parser.add_argument('--trim',type=int,default=24)
    args=parser.parse_args()
    require(0<=args.trim<args.count,'invalid trim')
    samples=timings(args.folder,args.count,args.compute,args.pipeline,args.full)
    result=summarize(samples,args.trim)
    result['delivery']=presentation(args.folder,samples,args.trim)
    print(json.dumps(result,indent=2))
