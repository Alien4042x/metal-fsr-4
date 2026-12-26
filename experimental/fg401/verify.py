"""Check an isolated FG 4.0.1 probe. Callback rates are not display FPS."""
import csv, filecmp, json, math, re, statistics, sys
from pathlib import Path
from probe import need, SPECS, DRIVER

def pixels(path,w,h):
    import numpy as np
    images=[]
    for name in ('prev','generated','current'):
        buf=np.fromfile(path/(name+'.rgba'),np.uint8)
        need(buf.size==w*h*4,'truncated '+name)
        rgb=buf.reshape(h,w,4)[:,:,:3]
        need(rgb.max()-rgb.min()>50,'flat '+name)
        images.append(rgb)
    stats=[]
    for i,j in [(0,2),(0,1),(1,2)]:
        delta=np.abs(images[i].astype(np.int16)-images[j]).max(axis=2)
        stats.append([int(np.count_nonzero(delta)),int(np.count_nonzero(delta>8))])
    need(all(changed>0 and strong>0 for changed,strong in stats),'stationary or repeated image')
    need(filecmp.cmp(path/'current.rgba',path/'moving-scene-rgba8.bin',shallow=False),
         'presented frame 4 differs from the scene readback')
    a,b,c=images
    motion=np.abs(a.astype(np.int16)-c)>32
    interpolated=int(np.count_nonzero(((np.minimum(a,c)<b)&(np.maximum(a,c)>b)&motion).any(axis=2)))
    need(interpolated>0,'no intermediate values on moving edges')
    return dict(real_pair=stats[0],prev_to_generated=stats[1],generated_to_current=stats[2],
                intermediate_pixels=interpolated)

def check_fg(data,n,capture):
    expected=[f'FG_CONFIG frame={i} rc=0 enabled=1' for i in range(n)]
    need(re.findall('^FG_CONFIG .*',data,re.M)==expected,'configure')
    need(re.findall('^FG_PREPARE .*',data,re.M)==[f'FG_PREPARE frame={i} rc=0' for i in range(n)],'prepare')
    for line in ['FG401_INIT hr=00000000','METAL_FG401 shader replacement 78/78 hr=00000000',
                 'FG_SWAPCHAIN_WRAP rc=0',
                 f'FG401_TOTAL inputs={n} callbacks={n} real={n} generated={n} errors=0 shaders=78 captured={7 if capture else 0}']:
        need(data.splitlines().count(line)==1,'missing or duplicate '+line)
    need(re.findall('^FG401_VERIFIED .*',data,re.M) in (['FG401_VERIFIED id=f600000081000001 name=4.0.1 *'],
                                                      ['FG401_VERIFIED id=f600000081000001 name=4.0.1']),'provider identity')

def gpu_times(data,n,duration):
    hz=re.findall(r'^FG401_GPU_HZ (\d+)$',data,re.M)
    need(len(hz)==1 and int(hz[0])>0,'missing or invalid GPU clock')
    matches=re.findall(r'^FG401_GPU frame=(\d+) start=(\d+) end=(\d+)$',data,re.M)
    need(len(matches)==n and len(re.findall('^FG401_GPU',data,re.M))==n+1,'missing or duplicate GPU timestamp')
    previous=0
    times=[]
    for i,(index,start,end) in enumerate(matches):
        a,b=int(start),int(end)
        need(int(index)==i and 0<a<b and a>=previous,'invalid or overlapping GPU timestamps')
        times.append(1000*(b-a)/int(hz[0]))
        previous=b
    need(sum(times)<=duration*1000 and (previous-int(matches[0][1]))/int(hz[0])<=duration,
         'GPU timestamps exceed wall clock')
    return times[5:]

CUTS=[96,112,156,159,160,162,170,182,192,193,194,196]

FRONT_CUTS=[7,22,25,29,55,62,66,84,87,91,96,196]

def profile(data,times,rows,front=False):
    cuts=FRONT_CUTS if front else CUTS
    need(data.splitlines().count('FG401_FRONT_COST first=2 last=90')==int(front),'wrong profile selection')
    # Five complete warm-up frames, then 4 mirrored sweeps. One full frame
    # follows every test prefix. It also exposes the wait for that prefix on
    # the CPU side, independently of intra-list timestamp interpolation.
    need(len(times)==8*len(cuts) and len(rows)==len(times)+5,'prefix sample count')
    steps=re.findall(r'^FG401_STEP index=(\d+) pso=(\d+) grid=(\d+),(\d+),(\d+)$',data,re.M)
    samples=re.findall(r'^FG401_PREFIX frame=(\d+) prepare=5 executed=(\d+)$',data,re.M)
    need(len(steps)==196 and len(samples)==len(rows) and
         len(re.findall(r'^FG401_(?:STEP|PREFIX)',data,re.M))==196+len(rows),'incomplete graph')
    for i,step in enumerate(steps):
        j,p,x,y,z=map(int,step)
        expected=[191,192,193,192,192][i] if i<5 else i-5
        need(i==j and p==expected and min(x,y,z)>0,'unexpected FG graph')
    schedule=[196]*5
    for cut in (cuts+cuts[::-1])*2:schedule.extend((cut,196))
    need([(int(i),int(v)) for i,v in samples]==list(enumerate(schedule)),'wrong prefix schedule')
    def aggregate(values):
        by_cut={cut:statistics.median(values[j] for j,v in enumerate(schedule[5::2]) if v==cut) for cut in cuts}
        need(by_cut[196]>by_cut[96]>0,'invalid prefix trend')
        segments={f'{a}-{b-1}':by_cut[b]-by_cut[a] for a,b in zip(cuts,cuts[1:])}
        if front:
            return dict(cumulative_ms=by_cut,psos_ms={f'{a-5}-{b-6}':by_cut[b]-by_cut[a]
                for a,b in zip(cuts,cuts[1:]) if b<=96},front_ms=by_cut[96]-by_cut[7])
        return dict(cumulative_ms=by_cut,segments_ms=segments,tail_ms=by_cut[196]-by_cut[156])
    return dict(mode='prefix-cost-only',resolution=[int(x) for x in re.search(r'READY direct_ffx_cube output=(\d+)x(\d+)',data).groups()],
                samples_per_cut=4,gpu=aggregate(times[::2]),following_wall=aggregate([float(r['wall_frame_ms']) for r in rows[6::2]]))

def check(data,rows,rec):
    n,w,h=rec['frames'],rec['width'],rec['height']
    capture=rec['pixels']
    need(rec['cube']==0 and rec['boot']==0 and rec['-w']==0,'process failed')
    need(rec['driver']==DRIVER and rec['provider']==SPECS['provider_sha256'],'inputs changed')
    need(n>=8 and len(rows)==n,'wrong number of frames')
    need(not re.search(r'FAIL|FG_FALLBACK|FG_PROVIDER_SWITCH|UNEXPECTED_FALLBACK|FG_LEGACY_PREPARE|RIFE_FG_PAIR',data),'unexpected fallback/error')
    mode=rec.get('mode','fg')
    timed=mode in ('gpu-timing','gpu-prefixes')
    need((timed or mode in ('fg','fsr-only')) and (mode=='fg' or not capture),'invalid probe mode')
    direct=mode=='fsr-only'
    if direct:
        need(re.findall('^FG401_CONTROL .*',data,re.M)==['FG401_CONTROL direct_swap=1'] and
             re.findall('^FG401_DIRECT .*',data,re.M)==[f'FG401_DIRECT inputs={n} present_ok={n} generated=0'],
             'unverified direct presents')
        need(not re.search(r'^(FG_|METAL_FG401|FG401_(?!CONTROL |DIRECT |DRAIN ))',data,re.M),
             'FG activity during control')
    else:
        need(not re.search('^FG401_(CONTROL|DIRECT)',data,re.M),'unexpected direct swap')
        check_fg(data,n,capture)
    need(('FG401_GPU' in data)==timed,'GPU timing mode mismatch')
    need(not ('FG401_GROUP' in data),'unsupported intra-list timestamps')
    need(data.splitlines().count('FG401_PROFILE_ONLY partial_dispatches=1')==int(mode=='gpu-prefixes') and
         ('FG401_PREFIX' in data or 'FG401_STEP' in data)==(mode=='gpu-prefixes'),'wrong prefix mode')
    need(f'READY direct_ffx_cube output={w}x{h} render={(w*10+8)//17}x{(h*10+8)//17} provider=4.0.2 ' in data,'wrong render size or provider')
    need('NATIVE_MODEL_PRESET frame=0 variant=v07_i8_balanced ' in data,'wrong model')
    if h>720:need(f'NATIVE_NEURAL_CAP source={w}x{h} neural={w*720//h}x720' in data,'neural cap')
    duration=re.findall(rf'^PASS direct_ffx_cube frames={n} captures={2 if capture else 0} duration_s=([\d.]+) ',data,re.M)
    need(len(duration)==1 and 0<float(duration[0])<100,'missing completion')
    for i,r in enumerate(rows):
        need((int(r['frame']),int(r['backend']),int(r['fsr4_dispatches']),int(r['original_dispatches']),
              int(r['outstanding']))==(i,4,i+1,0,0),'frame sequence or FSR4 bypass')
        need(int(r['submitted_fence'])>0 and r['submitted_fence']==r['completed_fence'],'fence')
        need(0<float(r['wall_frame_ms'])<60000,'invalid frame time')
        need(int(r['capture'])==int(capture and i in (4,6)),'capture mismatch')
        if direct:
            need(int(r['real_callbacks'])==int(r['generated_callbacks'])==0,'unexpected FG callbacks')
    result={'input':n,'generated':0 if direct else n,'resolution':[w,h],
            'provider':'disabled' if direct else 'AMD 4.0.1'}
    if not capture:
        need(n>=20,'insufficient timing frames')
        ms=[float(r['wall_frame_ms']) for r in rows[5:]]
        result.update(avg_ms=statistics.mean(ms),median_ms=statistics.median(ms),p95_ms=sorted(ms)[math.ceil(.95*len(ms))-1],
                      warm_inputs_s=1000/statistics.mean(ms),outputs_s_with_drain=(n+result['generated'])/float(duration[0]))
        if 'mode' in rec:
            drain=re.findall(r'^FG401_DRAIN elapsed_s=([\d.]+)$',data,re.M)
            need(len(drain)==1 and 0<float(rows[-1]['elapsed_s'])-1e-6<=float(drain[0])<=float(duration[0])+1e-6,
                 'missing or inconsistent drain')
            result['outputs_s_with_drain']=(n+result['generated'])/float(drain[0])
            result['mode']=mode
            for key in ('submit_wait_ms','present_ms','encode_ms'):
                values=[float(r[key]) for r in rows[5:]]
                need(all(0<=v<60000 for v in values),'invalid '+key)
                result['median_'+key]=statistics.median(values)
            if timed:
                need(data.splitlines().count('FG_SCHEDULING async=0')==1,'unknown GPU queue')
                times=gpu_times(data,n,float(drain[0]))
                result.update(generation_gpu_avg_ms=statistics.mean(times),generation_gpu_median_ms=statistics.median(times))
                if mode=='gpu-prefixes':return profile(data,times,rows,rec.get("front_cost",False))
    return result

def verify(path):
    rec=json.loads((path/'run.json').read_text())
    with (path/'frames.csv').open() as f:rows=list(csv.DictReader(f))
    result=check((path/'cube.log').read_text(errors='replace'),rows,rec)
    if rec['pixels']:result['rgb_delta_gt0_gt8']=pixels(path,rec['width'],rec['height'])
    return result

if __name__=='__main__':
    if len(sys.argv)<2:raise SystemExit('pass one or more run directories')
    for name in sys.argv[1:]:
        print(Path(name).name,json.dumps(verify(Path(name))))
