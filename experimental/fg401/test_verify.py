"""Regression checks on one successful local capture."""
import csv, json, sys, tempfile
from pathlib import Path
from verify import check, verify, pixels

def rejects(fn,*args):
    try:fn(*args)
    except (ValueError, KeyError, OSError):return
    raise AssertionError('unexpected pass')

def main():
    p=Path(sys.argv[1])
    print(verify(p))
    data=(p/'cube.log').read_text(errors='replace')
    rec=json.loads((p/'run.json').read_text())
    with (p/'frames.csv').open() as f: rows=list(csv.DictReader(f))
    for a,b in [('FG401_VERIFIED','FG401_MISSING'),('f600000081000001','f600000000c01006'),
                ('shaders=78','shaders=77'),('errors=0','errors=1'),('FG_PREPARE frame=2','FG_PREPARE frame=1'),
                ('captured=7','captured=0'),('PASS direct_ffx','CANCELLED direct_ffx')]:
        if a not in data: raise ValueError(a)
        rejects(check,data.replace(a,b),rows,rec)
    rejects(check,data,rows[:-1],rec)
    rejects(check,data,[dict(rows[0],wall_frame_ms=0)]+rows[1:],rec)
    rejects(check,data,rows,dict(rec,cube=1))
    with tempfile.TemporaryDirectory() as tmp:
        t=Path(tmp)
        rejects(pixels,t,2,1)
        for name in ('prev','current','generated'):
            (t/(name+'.rgba')).write_bytes(bytes([10,55,156,255,1,1,1,255]))
        rejects(pixels,t,2,1)
        (t/'generated.rgba').write_bytes(b'')
        rejects(pixels,t,2,1)
    # Derive a synthetic timing record to exercise denominator, warm-up and missing-data checks.
    expanded=[dict(rows[i%8],frame=i,fsr4_dispatches=i+1,capture=0,wall_frame_ms=10 if i>=5 else 100) for i in range(20)]
    log='\n'.join(line for line in data.splitlines() if not line.startswith(('FG401_DRAIN','PASS direct_ffx_cube')))+'\n'
    log=log.replace('errors=0 shaders=78 captured=7','errors=0 shaders=78 captured=0').replace(
        'inputs=8 callbacks=8 real=8 generated=8','inputs=20 callbacks=20 real=20 generated=20')
    for i in range(8,20):log+=f'\nFG_CONFIG frame={i} rc=0 enabled=1\nFG_PREPARE frame={i} rc=0\n'
    log+='FG401_DRAIN elapsed_s=0.66\nPASS direct_ffx_cube frames=20 captures=0 duration_s=0.67 contexts_created=1\n'
    timing=dict(rec,frames=20,pixels=False)
    timing.pop('mode',None)
    if check(log,expanded,timing)['warm_inputs_s']!=100:raise ValueError('timing')
    rejects(check,log,expanded[:-1],timing)
    # Control, ordinary FG and instrumented FG must each prove their path.
    expanded[-1]['elapsed_s']='0.65'
    check(log,expanded,dict(timing,mode='fg'))
    plain='\n'.join(l for l in log.splitlines() if not l.startswith(('FG','METAL_FG401')) or l.startswith('FG401_DRAIN'))
    plain+='\nFG401_CONTROL direct_swap=1\nFG401_DIRECT inputs=20 present_ok=20 generated=0\n'
    direct=[dict(r,real_callbacks=0,generated_callbacks=0) for r in expanded]
    control=dict(timing,mode='fsr-only')
    if check(plain,direct,control)['generated']!=0:raise ValueError('control')
    for bad in (plain.replace('present_ok=20','present_ok=19'),plain+'FG_CONFIG frame=1\n',
                plain.replace('FG401_DRAIN','MISSING'),log):
        rejects(check,bad,direct,control)
    rejects(check,plain,expanded,control)
    timed=dict(timing,mode='gpu-timing')
    gpu=log+'FG401_GPU_HZ 1000000\n'+''.join(
        f'FG401_GPU frame={i} start={i*10000+10} end={i*10000+5010}\n' for i in range(20))
    if check(gpu,expanded,timed)['generation_gpu_median_ms']!=5:raise ValueError('GPU timer')
    for bad in (log,gpu.replace('HZ 1000000','HZ 0'),gpu.replace('HZ 1000000','HZ 100'),
                gpu.replace('end=5010','end=10'),gpu.replace('frame=19 start','frame=18 start'),
                gpu.replace('start=10010','start=100'),gpu.replace('async=0','async=1')):
        rejects(check,bad,expanded,timed)
    from verify import profile,CUTS,FRONT_CUTS
    graph='READY direct_ffx_cube output=3440x1440\n'+''.join(
        f'FG401_STEP index={i} pso={p} grid=1,2,3\n'
        for i,p in enumerate([191,192,193,192,192,*range(191)]))
    schedule=[196]*5
    for cut in (CUTS+CUTS[::-1])*2:schedule.extend((cut,196))
    graph+=''.join(f'FG401_PREFIX frame={i} prepare=5 executed={cut}\n' for i,cut in enumerate(schedule))
    wall=[{'wall_frame_ms':v+10} for v in [0]+schedule[:-1]]
    times=schedule[5:]
    report=profile(graph,times,wall)
    if report['gpu']['tail_ms']!=40 or report['following_wall']['segments_ms']['159-159']!=1:raise ValueError('prefix timing')
    for bad in (graph.replace('pso=193 ','pso=192 '),graph.replace('prepare=5','prepare=4'),
                graph.replace('executed=96','executed=112'),graph.replace('grid=1,2,3','grid=1,0,3')):
        rejects(profile,bad,times,wall)
    rejects(profile,graph,times[:-1],wall)
    rejects(profile,graph,[0]*len(times),wall)
    rejects(check,gpu+graph,expanded,timed)
    front=graph.split('FG401_PREFIX')[0]+'FG401_FRONT_COST first=2 last=90\n'
    sweep=[196]*5
    for cut in (FRONT_CUTS+FRONT_CUTS[::-1])*2:sweep.extend((cut,196))
    front+=''.join(f'FG401_PREFIX frame={i} prepare=5 executed={cut}\n' for i,cut in enumerate(sweep))
    rows=[{'wall_frame_ms':v+10} for v in [0]+sweep[:-1]]
    report=profile(front,sweep[5:],rows,True)
    assert report['gpu']['front_ms']==89
    assert report['following_wall']['psos_ms']['61-78']==18
    rejects(profile,front,sweep[5:],rows,False)
    rejects(profile,front.replace('executed=7','executed=0',1),sweep[5:],rows,True)
    rejects(profile,front,sweep[5:-1],rows,True)
    print('PASS FG401 validation controls')

if __name__=='__main__':
    main()
