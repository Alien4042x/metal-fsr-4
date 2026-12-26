"""Run full AMD 4.0.1 generation with or without the Metal replacement for PSOs 2–148 and 154–188."""
import argparse, csv, filecmp, hashlib, json, re, statistics, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import probe
from probe import need
from verify import verify

SCRATCH=232915648
SHA=r'[0-9a-f]{64}'
TAIL=re.compile(r'FG401_TAIL frame=(\d+) mode=([a-z]+) prepare=5 dx12=(\d+) metal=(\d+) '
                r'bytes=(\d+) wall_ms=(\d+\.\d{6}) native_ms=(\d+\.\d{6})')

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

STAGE=re.compile(r'FG401_STAGE frame=(\d+) first=(\d+) gpu_ms=(\d+\.\d{6}) cpu_in_ms=(\d+\.\d{6}) '
                 r'cpu_out_ms=(\d+\.\d{6}) call_ms=(\d+\.\d{6}) mapped=([01])')

SPLIT=re.compile(r'FG401_SPLIT frame=(\d+) head_ms=(\d+\.\d{6}) middle_ms=(\d+\.\d{6}) tail_ms=(\d+\.\d{6})')

def check_log(text,kind,n,pixels,version=1):
    need((version==1 and kind in ('control','metal')) or
         (version==2 and kind in probe.TAIL_MODES and kind not in probe.FRONT) or
         (version==3 and kind in probe.TAIL_MODES and kind not in probe.FULL_EARLY) or
         (version==4 and kind in probe.TAIL_MODES and kind not in probe.STEM) or
         (version==5 and kind in probe.TAIL_MODES),'unexpected trial version')
    starts=([2 if kind in probe.STEM else 57 if kind in probe.FRONT else 91] if kind in probe.DOUBLE else [])+([] if kind=='control' else [156 if kind=='metal' else 154])
    early_stop=149 if kind in probe.FULL_EARLY else 107
    indices=[i for start in starts for i in range(start,early_stop if start<=91 else 189)]
    byte_count=sum((28 if start in (2,57) and kind in probe.FULL_EARLY else 24 if start==57 else 16 if start==91 else 64)<<20 for start in starts)
    lines=text.splitlines()
    shared=[line for line in lines if line.startswith('FG401_SHARED')]
    if kind in probe.SHARED:
        byte_count=0
        backing=(SCRATCH+65535)&~65535
        need(shared==[f'FG401_SHARED bytes={SCRATCH} backing={backing} in_place=1'],'shared scratch mapping')
    else:need(not shared,'unexpected shared mapping')
    programs=[line for line in lines if line.startswith('TAIL_PIPELINE')]
    expected=[f'TAIL_PIPELINE pso={i} width=32' for i in indices]
    need(programs==expected,'unexpected compiled Metal pipeline set')
    need(not any(marker in text for marker in ('BRIDGE_UPSTREAM_TIMEOUT','BRIDGE_COMPLETION_TIMEOUT',
             'BRIDGE_ORPHAN_SPLIT','BRIDGE abandoned')), 'bridge did not complete')
    records=[line for line in lines if line.startswith('FG401_TAIL')]
    need(len(records)==n,'missing or duplicate tail records')
    wall,native,counts=[],[],set()
    for i,line in enumerate(records):
        m=TAIL.fullmatch(line)
        need(m and int(m[1])==i and m[2]==kind,f'wrong tail execution for frame {i}')
        dx,metal,size=map(int,m.group(3,4,5))
        w,t=map(float,m.group(6,7))
        need(0<w<60000,'invalid generation wall time')
        if indices:
            need((dx,metal)==(191-len(indices),len(indices)) and size==byte_count and 0<t<=w,'incomplete Metal generation')
        else:
            need((dx,metal,size,t)==(191,0,0,0),'incomplete DX12 generation')
        wall.append(w)
        native.append(t)
        counts.add(size)
    need(len(counts)==1,'inconsistent tail buffer sizes')
    if not pixels:
        drain=re.findall(r'^FG401_DRAIN elapsed_s=([0-9.]+)$',text,re.M)
        need(len(drain)==1 and sum(wall)<=float(drain[0])*1000+.001,'generation intervals exceed drain')
    images=[line for line in lines if line.startswith('FG401_IMAGE')]
    need(len(images)==(n if pixels else 0),'missing or unexpected image hashes')
    hashes=[]
    for i,line in enumerate(images):
        m=re.fullmatch(rf'FG401_IMAGE frame={i} sha256=({SHA})',line)
        need(m,'wrong image sequence')
        hashes.append(m[1])
    result=dict(tail=kind,tail_bytes=counts.pop())
    stages=[line for line in lines if line.startswith('FG401_STAGE')]
    need(len(stages)==(n*len(starts) if version>=2 else 0),'missing or extra stage timings')
    split=[line for line in lines if line.startswith('FG401_SPLIT')]
    need(len(split)==(n if version>=5 and kind in probe.DOUBLE else 0),'missing or extra submission timings')
    if stages:
        parts=[]
        samples={i:[] for i in starts}
        for i in range(n):
            gpu=total=0
            for j,start in enumerate(starts):
                m=STAGE.fullmatch(stages[i*len(starts)+j])
                need(m and int(m[1])==i and int(m[2])==start and int(m[7])==int(kind in probe.MAPPED),
                     'wrong execution stage')
                g,cin,cout,call=map(float,m.group(3,4,5,6))
                need(0<g<=call and g+cin+cout<=call+0.01 and
                     ((cin==cout==0) if kind in probe.MAPPED else min(cin,cout)>0),'bad stage interval')
                gpu+=g
                total+=call
                samples[start].append((g,cin,cout,call))
            need(abs(native[i]-gpu)<.000003 and total<=wall[i]+.00001,'stage timing mismatch')
            if split:
                m=SPLIT.fullmatch(split[i])
                need(m and int(m[1])==i,'wrong submission timing index')
                intervals=tuple(map(float,m.groups()[1:]))
                # The gaps include the surrounding D3D12 dispatches, transfers,
                # queue signalling and waits. The two native calls are separate.
                gap=wall[i]-total-sum(intervals)
                need(min(intervals)>0 and -.00001<=gap<=.1,'inconsistent submission timings')
                parts.append(intervals)
        if not pixels:
            if parts:
                result['split_ms']=dict(zip(('head','middle','tail'),map(statistics.median,zip(*parts[5:]))))
            result['stages_ms']={str(start):dict(zip(('gpu','cpu_in','cpu_out','call'),
                map(statistics.median,zip(*values[5:])))) for start,values in samples.items()}
    if pixels:result['image_sha256']=hashes
    else:
        result.update(generation_wall_median_ms=statistics.median(wall[5:]),
                      native_median_ms=statistics.median(native[5:]))
    return result

def camera(path,pixels):
    with (path/'frames.csv').open() as f:rows=list(csv.DictReader(f))
    elapsed=0
    motion=[]
    for i,row in enumerate(rows):
        elapsed+=float(row['wall_frame_ms'])
        need(abs(elapsed-float(row['elapsed_s'])*1000)<.002,'inconsistent wall clock')
        angle,reset,menu=row['angle'],row['reset'],row['menu_open']
        need(abs(float(angle)-i*.65/60)<1e-6 and menu=='0' and
             reset==str(int(i==0 or (pixels and i==6))),'wrong camera path')
        motion.append((angle,reset,menu))
    return motion

def validate(path):
    rec=json.loads((path/'run.json').read_text())
    kind,n,pixels=rec['tail'],rec['frames'],rec['pixels']
    version=rec.get('tail_version',1)
    need(kind in probe.TAIL_MODES and (rec['width'],rec['height'])==(3440,1440)
         and ((pixels is True and rec['mode']=='fg' and n==8)
              or (pixels is False and rec['mode']=='gpu-timing' and 20<=n<=160))
         and not (rec.get('capture176') or rec.get('capture168_176')),'incorrect full generation mode')
    need(rec['shader_build'].startswith('reference-') and rec['started_ns']>0,'wrong reference build')
    keys=set(probe.tail_files(kind))
    hashes=rec['tail_sha256']
    need(set(hashes)==keys and all(re.fullmatch(SHA,h) for h in hashes.values()),'incomplete tail hashes')
    for key in ('native_sha256','loader_sha256','adapter_sha256','cube_sha256','scene_sha256'):
        need(re.fullmatch(SHA,rec[key]),'invalid '+key)
    for name,key in [('fg401.exe','cube_sha256'),('amdxc64.dll','adapter_sha256'),('scene_ffx_gamepath.hlsl','scene_sha256')]:
        need(digest(path/'fixture'/name)==rec[key],'fixture mismatch '+name)
    result=verify(path)
    motion=camera(path,pixels)
    text=(path/'cube.log').read_text(errors='replace')
    need('FG401_CAPTURE' not in text and 'FG401_BINDING_ERROR' not in text,'conflicting captures')
    if version>=3:
        presets=re.findall(r'^NATIVE_MODEL_PRESET .*$',text,re.M)
        need(presets==[f'NATIVE_MODEL_PRESET frame={i} variant=v07_i8_balanced render=2024x847 output=3440x1440 reset=1'
                       for i in ([0,6] if pixels else [0])],'wrong live upscaler preset')
        need(text.splitlines().count('NATIVE_NEURAL_CAP source=3440x1440 neural=1720x720')==len(presets)
             and text.count('READY direct_ffx_cube output=3440x1440 render=2024x847 provider=4.0.2 ')==1,
             'wrong model size or provider')
    result.update(check_log(text,kind,n,pixels,version))
    if version>=4 and not pixels:
        from pace import measure
        result['cadence']=measure(text,n)
    if pixels:
        need(digest(path/'generated.rgba')==result['image_sha256'][4],'frame 4 image mismatch')
        scratch=probe.capture_hashes(path,[('u0-before',SCRATCH),('u0-after',SCRATCH)])
        need(scratch['u0-before']!=scratch['u0-after'],'PSO 156–188 scratch unchanged')
        if version>=2:
            scratch.update(probe.capture_hashes(path,[('early-before',SCRATCH),('early-after',SCRATCH)]))
            need(scratch['early-before']!=scratch['early-after'],'early scratch unchanged')
            scratch.update(probe.capture_hashes(path,[('t0',10657152)]))
            bindings=re.findall(r'^FG401_CONSTANT pso=(\d+) sha256=('+SHA+r')$',text,re.M)
            constants=[i for i in range(2 if version>=5 else 57 if version>=3 else 91,149 if version>=4 else 107)
                       if i not in probe.PREFETCH]+list(range(154,189))
            need([int(p) for p,h in bindings]==constants and text.count('FG401_CONSTANT ')==len(constants),
                 'missing or invalid constants')
            result['constants_sha256']={p:h for p,h in bindings}
        result['scratch_sha256']=scratch
    return rec,result,motion

def compare(paths, *, replay=None):
    paths=[p.resolve(strict=True) for p in paths]
    need(len(paths)==len(set(paths))==6,'two distinct captures and four distinct timing runs required')
    records,results,cameras=zip(*(validate(p) for p in paths))
    for path,result in zip(paths,results):
        need(result==json.loads((path/'verified.json').read_text()),'saved verification mismatch '+path.name)
    need(all(r.get('tail_version',1)==1 for r in records),'use benchmark.py with two-stage captures')
    need([r['tail'] for r in records]==['control','metal','control','metal','metal','control']
         and [r['pixels'] for r in records]==[True,True,False,False,False,False],'expected captures A/B and timings A/B/B/A')
    need(all(a['started_ns']<b['started_ns'] for a,b in zip(records[2:],records[3:])),'incorrect timing chronology')
    for key in ('cube_sha256','native_sha256','adapter_sha256','loader_sha256','scene_sha256','driver','provider','shader_build'):
        need(len({r[key] for r in records})==1,'different '+key)
    need(records[1]['tail_sha256']==records[3]['tail_sha256']==records[4]['tail_sha256'],'different Metal builds')
    need(results[1]['tail_bytes']==results[3]['tail_bytes']==results[4]['tail_bytes'],'different Metal buffer sizes')
    need(cameras[0]==cameras[1] and cameras[2]==cameras[3]==cameras[4]==cameras[5],'different motion or frame count')
    need(results[0]['image_sha256']==results[1]['image_sha256'],'generated frames differ')
    for name in ('prev.rgba','generated.rgba','current.rgba','u0-after.bin'):
        need(filecmp.cmp(paths[0]/name,paths[1]/name,shallow=False),'different '+name)
    same=filecmp.cmp(paths[0]/'u0-before.bin',paths[1]/'u0-before.bin',shallow=False)
    need(same or replay is not None,'different u0-before.bin, replay both inputs before comparison')
    out=dict(order='ABBA',captures=[p.name for p in paths[:2]],runs=[p.name for p in paths[2:]],
             identical_rgba=True,identical_generated_frames=8,identical_scratch_inputs=same,identical_scratch_outputs=True,
             resolution=results[0]['resolution'],frames=records[2]['frames'],warmup=5,
             tail_bytes=results[1]['tail_bytes'],native_median_ms=[results[i]['native_median_ms'] for i in (3,4)])
    if replay is not None:
        proof=replay(paths[:2],records[:2],results[:2])
        need(proof['dispatches']==[33,33] and proof['output_mismatch_bytes']==[0,0]
             and (proof['input_delta_bytes']==0)==same,'invalid controlled replay')
        out['controlled_replay']=proof
    for key in ('generation_wall_median_ms','generation_gpu_median_ms','median_ms','p95_ms','outputs_s_with_drain'):
        values=[r[key] for r in results[2:]]
        a=statistics.mean((values[0],values[3]))
        b=statistics.mean(values[1:3])
        out[key]=dict(values=values,reference=a,candidate=b,change=b-a,change_percent=(b/a-1)*100)
    return out

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind',nargs='?',choices=probe.TAIL_MODES)
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--timing',nargs='?',const=40,type=int)
    parser.add_argument('--compare',help='legacy v1 runs only, use benchmark.py for current captures',nargs=6,type=Path,metavar=('CAP_A','CAP_B','A1','B1','B2','A2'))
    args=parser.parse_args()
    if args.compare:
        need(not args.kind and not args.run and args.timing is None,'comparison requires only saved runs')
        print(json.dumps(compare(args.compare),indent=2))
        return
    need(args.kind and (args.timing is None or 20<=args.timing<=160),'expected a strategy and valid frame count')
    cfg,files=probe.inputs(probe.OUT/'inputs.json')
    if args.kind!='control':
        from prepare import check_sources
        check_sources(probe.OUT/'tail',args.kind)
        probe.tail_hashes(args.kind)
    print('FG401_INPUTS verified=78 tail='+args.kind,flush=True)
    if not args.run:return
    path=probe.run(cfg,files,3440,1440,args.timing or 8,args.timing is None,
                   'gpu-timing' if args.timing else 'fg',tail=args.kind)
    _,result,_=validate(path)
    summary=json.dumps(result,indent=2)
    (path/'verified.json').write_text(summary+'\n')
    print(summary)

if __name__=='__main__':main()
