"""Verify cached D3D12 CBVs across upload churn in isolated SDK 2.4.0 Cube."""
import argparse
import csv
import json
import math
import re
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
from overlap_trial import OUT, PAIR, PREPARED, app, camera, kcd, need, route, smoke

base_scene=camera.scene
check_samples=camera.check_samples
DLL=OUT/'upload.dll'
CONTROL=OUT/'city-rays.dll'


def ring(source,timing=False):
    source=base_scene(source,timing=timing)
    # One address is requested once at creation. Its owner stays alive.
    # The lower address is queried again, so a lost upper address is a
    # gap, not an empty index. Stress leaves the cached view idle for 64
    # inputs to age out its priority before each fresh eviction.
    edits=[
        ('ID3D12Resource* perView=nullptr;', '''ID3D12Resource *lower=nullptr,*upper=nullptr,*churn[520]{};
 D3D12_GPU_VIRTUAL_ADDRESS saved=0;
 unsigned turn=0;'''),
        ('perView=buffer(1280,D3D12_HEAP_TYPE_UPLOAD);','''
  lower=buffer(2048,D3D12_HEAP_TYPE_UPLOAD);
  upper=buffer(2048,D3D12_HEAP_TYPE_UPLOAD);
  if(lower->GetGPUVirtualAddress()>upper->GetGPUVirtualAddress())std::swap(lower,upper);
  saved=upper->GetGPUVirtualAddress();
  for(auto& staging:churn)staging=buffer(1280,D3D12_HEAP_TYPE_UPLOAD);'''),
        ('float cb[1280/4]{};', '''float cb[1280/4]{};
  const unsigned index=turn++;
  if(index%96==0){
   for(auto* staging:churn)need(staging->GetGPUVirtualAddress()!=0,"staging GPU address");
   printf("CAMERA_CHURN input=%u buffers=520\\n",index);
  }
  const bool cached=index%3==2;
  auto* perView=cached?upper:lower;
  const auto va=(cached?saved:lower->GetGPUVirtualAddress())+512;'''),
        ('const auto va=perView->GetGPUVirtualAddress();',''),
        ('std::memcpy(cpu,cb,sizeof(cb));','std::memcpy(static_cast<unsigned char*>(cpu)+512,cb,sizeof(cb));'),
        ('proj[14]=1;', 'proj[14]=1;std::memset(proj,0,16*sizeof(float));')]
    for old,new in edits:
        need(source.count(old)==1,'changed camera fixture: '+old)
        source=source.replace(old,new)
    if timing:
        need(source.count('index%3==2')==1,'missing camera rotation')
        source=source.replace('index%3==2','index%96<32')
    return source


def control_scene(source):
    # Only the historical DLL is expected to skip exactly one frame in three.
    source=ring(source)
    for old,new in [('s.reportHudProbe(CheckAllProfiles?frames:0);','s.reportHudProbe(frames-frames/3);'),
                    ('count==2*frames&&stats.PresentCount==count','count==2*frames-frames/3&&stats.PresentCount==count')]:
        need(source.count(old)==1,'control expectations changed')
        source=source.replace(old,new)
    return source


def verify_rows(rows,count,control=False):
    need(count>0 and len(rows)==count,'missing cadence data')
    for i,r in enumerate(rows,1):
        expected=i-i//3 if control else i
        need(r['mode']=='amd402' and (r['width'],r['height'],r['render_width'],r['render_height'])==
             ('3440','1440','1720','720') and int(r['game_ok'])==i and
             int(r['generated'])==int(r['captured'])==int(r['queue_copies'])==expected and
             r['missing']==r['failures']==r['other_status']=='0',f'bad cadence at {i}')
    return expected


def spacing(rows,queries):
    """Intervals between observed DXGI presents. Include workload changes."""
    need(len(rows)==len(queries) and len(rows)>8,'missing observations')
    startup,intervals=[],[]
    prev=uncertainty=None
    for i,(r,q) in enumerate(zip(rows,queries)):
        need(int(r['i'])==int(q['i'])==i,'out of order')
        for field,n in (('first','1'),('second','2')):
            at=int(r[field])
            cost=int(q['q'+n])
            pause=int(q['gap'+n])
            need(at>0 and (prev is None or prev<=at) and min(cost,pause)>=0,'invalid timing')
            # A count can advance more than once per query. Retain the zero
            # intervals in the statistics and flag them as unresolved.
            if prev is not None:
                target=intervals if i>=8 else startup
                target.append((i,at-prev,cost+pause,uncertainty))
            prev,uncertainty=at,cost+pause
    def describe(samples):
        gaps=sorted(d for _,d,_,_ in samples)
        need(gaps and sum(gaps)>0,'empty presentation interval')
        def ms(p):
            return gaps[math.ceil(p*len(gaps))-1]/1000
        return dict(outputs=len(gaps),fps=round(1e6*len(gaps)/sum(gaps),2),
                    p50_ms=ms(.5),p95_ms=ms(.95),p99_ms=ms(.99),max_ms=ms(1),
                    merged=gaps.count(0),over_33ms=sum(d*30>1000000 for d in gaps),
                    over_50ms=sum(d>50000 for d in gaps),
                    poll_over_4ms=sum(max(curr,prior)>4000 for _,d,curr,prior in samples),
                    confirmed_over_33ms=sum((d-curr)*30>1000000 for _,d,curr,prior in samples))
    result={'all':describe(intervals),'startup':describe(startup)}
    result['long_intervals']=[
        dict(input=i,output=1+j%2,ms=d/1000,poll_ms=curr/1000)
        for j,(i,d,curr,_) in enumerate(intervals) if d*30>1000000]
    for j in (0,1):
        group=[x for x in intervals if x[0]//96%2==j]
        if group:result[str(48+8*j)]=describe(group)
    return result


def verify_maps(trace,count,*,min_adds=1):
    match=re.findall(r' CAMERA_UPLOAD frames=(\d+) misses=(\d+) map_adds=(\d+) map_views=(\d+) evictions=(\d+)',trace)
    need(len(match)==1,'missing or repeated cache report')
    frames,misses,added,views,evictions=map(int,match[0])
    need(frames==count and misses==0 and added>=min_adds and views==count//3 and evictions>0,
         'expected every cached camera from a successful Map')
    return dict(map_adds=added,map_views=views,misses=misses,evictions=evictions)


def verify(folder,count,control=False,pacing='default',*,save=True):
    trace=(folder/'dxgi.log').read_text()
    log=(folder/'game.log').read_text(errors='replace')
    record=json.loads((folder/'check.json').read_text())
    need(record['dxgi']==app.sha(CONTROL if control else DLL) and not record['visible']
         and record['frames']==count and record['tail']['game.dylib']==app.sha(PREPARED),
         'unexpected Cube build')
    need('CONTEXT version=4.0.2 id=f600000001000002 shaders=78 mode=fast ' in trace
         and ' ASYNC enabled=1' in trace and 'camera=static-test' not in trace
         and ' ERROR ' not in trace and ' ASYNC_FALLBACK ' not in trace,'unexpected provider')
    need(list(map(int,re.findall(r'CAMERA_CHURN input=(\d+) buffers=520',log)))==list(range(0,count,96)),
         'incomplete upload churn')
    with (folder/'cadence.csv').open() as f:
        cadence=list(csv.DictReader(f))
        generated=verify_rows(cadence,count,control)
    with (folder/'frames.csv').open() as f:
        frames=list(csv.DictReader(f))
    need(len(frames)==count and all(
         int(r['frame'])==i and int(r['fsr4_dispatches'])==i+1 and r['original_dispatches']=='0'
         and int(r['reset'])==int(i==0) and r['generated_callbacks']==cadence[i]['generated']
         for i,r in enumerate(frames)), 'wrong upscaler, reset or FG callback count')
    total=count+generated
    expected_mode='FG_PACING mode='+pacing+('' if pacing=='default' else ' rc=0')
    need([s for s in log.splitlines() if s.startswith('FG_PACING mode=')]==[expected_mode]
         and 'FG_PACING_SWAPCHAIN query=0 version=3.1.7' in log
         and 'model=FSR4L-i8 version=4.1.2 ' in log,'unexpected upscaler or pacing')
    need(f'PASS direct_ffx_cube frames={count} ' in log and
         f'HUD_BOUNDARY_PROBE_STATS captured={generated} missing=0 generated={generated}\n' in log and
         f'BACKEND_DRAIN phase=0 hr=00000000 count={total} stats_hr=00000000 stats_count={total} ' in log,
         'presentation counters disagree')
    misses=re.findall(r' CAMERA_MISS count=\d+ action=original reason=(\w+)',trace)
    result=dict(originals=count,generated=generated,outputs=total,dxgi=record['dxgi'],pacing=pacing)
    if control:
        need(count==24 and misses==['upload_gap']*4,'did not reproduce upload_gap')
        result['skipped']=count-generated
    else:
        need('CAMERA_MISS' not in trace and 'projection=rejected' not in trace and
             'projection=rays' in trace,'dropped camera')
        result.update(verify_maps(trace,count,min_adds=max(1,count//96)))
    if count>24:
        with (folder/'latency.csv').open() as f, (folder/'queries.csv').open() as q:
            samples=list(csv.DictReader(f))
            need(len(samples)==count,'missing output timestamps')
            timing=spacing(samples,list(csv.DictReader(q)))
            for gap in timing['long_intervals']:
                frame=frames[gap['input']]
                # The corresponding input's timings give context, not GPU
                # attribution. Presentation runs on an independent thread.
                for field in ('wall_frame_ms','encode_ms','submit_wait_ms','present_ms'):
                    value=float(frame[field])
                    need(math.isfinite(value) and value>=0,'invalid scene timing')
                    gap[field]=round(value,3)
            result['dxgi_spacing']=timing
    if not save:return result
    (folder/'upload.json').write_text(json.dumps(result,indent=2)+'\n')
    print(f'Verified {count} originals + {generated} generated = {total} DXGI outputs')


def run(name,dry=False,control=False,blocks=0,pacing='default'):
    folder=app.run_dir(name,'smoke-runs')
    need(not (control and blocks) and (blocks or pacing=='default'),'incompatible camera mode')
    need(not folder.exists(),'fresh name required')
    dll=CONTROL if control else DLL
    def samples(log,trace):
        return check_samples(log,trace,cached_ring=True)
    with route(True),patch.object(kcd,'PIN',PREPARED),patch.object(camera,'scene',ring), \
            patch.object(camera,'check_samples',samples), \
            patch.dict(camera.SETTINGS,METAL_FG401_LATENCY='4',METAL_FG_EARLY_RECORD='1',METAL_FG_HANDOFF='park'):
        if blocks:
            prepare=smoke.prepare
            def stage(*args):
                fx,prefix,env=prepare(*args)
                env.update(METAL_FG_EARLY_RECORD='1',METAL_FG_HANDOFF='park')
                return fx,prefix,env
            with patch.object(smoke,'prepare',stage):
                camera.stress_test(name,dll,PAIR,dry,4,blocks=blocks,pacing_mode=pacing)
        elif control:
            with patch.object(camera,'broken_view',control_scene), \
                    patch.object(camera,'verify_recovery',lambda d:verify(d,24,True)):
                camera.run(name,dll,PAIR,dry,reject=True)
        else:
            camera.run(name,dll,PAIR,dry)
    if not dry and not control:verify(folder,blocks*96 or 24,pacing=pacing)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--control',action='store_true')
    cli.add_argument('--dry-run',action='store_true')
    cli.add_argument('--blocks',type=int,choices=(2,4,8,16,32),default=0)
    cli.add_argument('--pacing',choices=('default','even','set-a','set-b','fence'),default='default')
    args=cli.parse_args()
    run(args.name,args.dry_run,args.control,args.blocks,args.pacing)
