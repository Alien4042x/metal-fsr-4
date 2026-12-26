"""Verify live FG4.0.1 captures, then compare forward and reverse timing sweeps."""
import argparse
import filecmp
import json
from pathlib import Path
import statistics
import numpy as np
import run
import probe
from probe import need

KEYS=('cube_sha256','native_sha256','adapter_sha256','loader_sha256',
      'scene_sha256','driver','provider','shader_build','tail_version')
STATS=('generation_wall_median_ms','generation_gpu_median_ms','median_ms','p95_ms',
       'outputs_s_with_drain','native_median_ms')

def read(path):
    rec,result,camera=run.validate(path)
    need(rec.get('tail_version') in (2,3,4,5),'expected instrumented cube')
    need(result==json.loads((path/'verified.json').read_text()),'inconsistent verification '+path.name)
    return rec,result,camera

def unchanged_delta(before,after,other_before,other_after,*,stem=False):
    # For snapshots beginning at 57, PSO 59 first writes at byte 5032080.
    # Accept only bytes inherited unchanged from both original inputs.
    offset=5032080
    arrays=before,after,other_before,other_after
    need(all(a.size==run.SCRATCH and a.dtype==np.uint8 for a in arrays),'incomplete scratch')
    need(np.array_equal(before[offset:],other_before[offset:]) and
         np.array_equal(after[offset:],other_after[offset:]),'early tensor mismatch')
    if stem:
        # The v5 snapshot starts before pass 2. Unlike v3/v4, 8 and 16 now
        # update two channel spans within the low 18-channel tensor. Accept
        # only the exact same set of inherited, untouched differences.
        diff=np.flatnonzero(before[:offset]!=other_before[:offset])
        need(np.array_equal(diff,np.flatnonzero(after[:offset]!=other_after[:offset])) and
             np.array_equal(before[diff],after[diff]) and np.array_equal(other_before[diff],other_after[diff]),
             'different low tensor results')
        return int(diff.size)
    for a,b in [(before,after),(other_before,other_after)]:
        need(np.array_equal(a[:offset],b[:offset]),'write below early tensors')
    return int(np.count_nonzero(before[:offset]!=other_before[:offset]))

def scratch(p,name):
    f=p/(name+'.bin')
    need(f.stat().st_size==run.SCRATCH,'invalid '+name)
    return np.memmap(f,mode='r',dtype=np.uint8)

def pixels(paths,records,results,cameras):
    need(records[0]['tail']=='control' and all(r['pixels'] for r in records),'reference capture first')
    need(len({r['tail'] for r in records})==len(paths) and len(paths)>1,'duplicate or missing variant')
    need(all(c==cameras[0] for c in cameras),'different motion')
    ref=results[0]
    out={}
    a,b=[scratch(paths[0],'early-'+k) for k in ('before','after')]
    base=scratch(paths[0],'u0-before')
    for path,rec,result in zip(paths[1:],records[1:],results[1:]):
        kind=rec['tail']
        need(result['image_sha256']==ref['image_sha256'],'different generated frames '+kind)
        need(result['constants_sha256']==ref['constants_sha256'],'different tensor constants')
        for k in ('t0','u0-after'):
            need(result['scratch_sha256'][k]==ref['scratch_sha256'][k],'different '+k)
        for k in ('prev','generated','current'):
            need(filecmp.cmp(paths[0]/(k+'.rgba'),path/(k+'.rgba'),shallow=False),'different '+k)
        delta=unchanged_delta(a,b,scratch(path,'early-before'),scratch(path,'early-after'),stem=rec['tail_version']>=5)
        before=scratch(path,'u0-before')
        need(np.array_equal(base[7<<20:],before[7<<20:]),'unexpected late input difference')
        out[kind]=dict(capture=path.name,identical_generated_images=8,identical_neighbours=True,
                       early_input_delta_bytes=delta,early_output_delta_bytes=delta,early_changed_mismatches=0,
                       late_input_delta_bytes=int(np.count_nonzero(base[:7<<20]!=before[:7<<20])),
                       late_output_mismatch_bytes=0)
    return out

def timings(paths,records,results,cameras,cap):
    from pace import measure
    order=[r['tail'] for r in records]
    half=len(order)//2
    need(half>=2 and order==order[:half]+order[:half][::-1] and len(set(order[:half]))==half,
         'need distinct ordered runs followed by exact reverse')
    need(all(a['started_ns']<b['started_ns'] for a,b in zip(records,records[1:])),'incorrect chronology')
    need(all(c==cameras[0] for c in cameras),'different timing cameras')
    for r in records:
        need(not r['pixels'] and r['tail'] in cap and r['tail_sha256']==cap[r['tail']]['tail_sha256'],
             'timing without matching capture')
    out={}
    for i,kind in enumerate(order[:half]):
        pair=i,len(order)-1-i
        row=dict(runs=[paths[j].name for j in pair])
        for key in STATS:
            values=[results[j][key] for j in pair]
            row[key]=dict(values=values,mean=statistics.mean(values))
        row['stage_medians_ms']=[results[j].get('stages_ms',{}) for j in pair]
        if records[i].get('tail_version',1)>=5 and kind in probe.DOUBLE:
            row['split_medians_ms']=[results[j]['split_ms'] for j in pair]
        if records[i].get('tail_version',1)>=4:
            row['cadence']=[results[j]['cadence'] for j in pair]
            if set(cap).intersection(probe.SHARED):
                row['cadence']=[measure((paths[j]/'cube.log').read_text(errors='replace'),
                                        records[j]['frames'],spacing=True) for j in pair]
            need(len({(q['api'],q['sync_interval'],q['flags']) for q in row['cadence']})==1,
                 'inconsistent presentation settings')
        out[kind]=row
    return out

def generation_distribution(paths,kind,frames,version=4,*,budgets=False):
    # Pool both sweeps only for percentiles and generation time budgets.
    # Each run contributes equally after five complete warmup inputs.
    samples=[]
    for path in paths:
        lines=(path/'cube.log').read_text(errors='replace').splitlines()
        rows=[run.TAIL.fullmatch(line) for line in lines if line.startswith('FG401_TAIL')]
        need(len(rows)==frames and frames>5 and all(m and int(m[1])==i and m[2]==kind
             for i,m in enumerate(rows)),'incomplete distribution')
        samples.extend(float(m[6]) for m in rows[5:])
    need(len(paths)==2 and all(0<x<60000 for x in samples),'invalid generation times')
    distribution=dict(samples=len(samples),within_50_ms=sum(x<=50 for x in samples),
                p95_ms=sorted(samples)[(95*len(samples)+99)//100-1],max_ms=max(samples))
    if version>=5:distribution.update(within_15_ms=sum(x<=15 for x in samples),min_ms=min(samples))
    if budgets:
        for period in (5,8,12):
            distribution[f'within_{period}_ms']=sum(x<=period for x in samples)
    return distribution


def compare(captures,runs):
    paths=[p.resolve(strict=True) for p in captures+runs]
    need(len(paths)==len(set(paths)) and len(captures)>=2,'need distinct directories')
    records,results,cameras=zip(*(read(p) for p in paths))
    for k in KEYS:need(len({r[k] for r in records})==1,'different '+k)
    hashes={}
    for rec in records:
        for name,value in rec['tail_sha256'].items():
            need(hashes.setdefault(name,value)==value,'different '+name)
    n=len(captures)
    out=dict(reference=paths[0].name,resolution=results[0]['resolution'],
             images=pixels(paths[:n],records[:n],results[:n],cameras[:n]),
             cube_sha256=records[0]['cube_sha256'],library_sha256=hashes['tail.dylib'])
    if runs:
        cap={r['tail']:r for r in records[:n]}
        out.update(frames=records[n]['frames'],warmup=5,
                   timing=timings(paths[n:],records[n:],results[n:],cameras[n:],cap))
        if records[0]['tail_version']>=4:
            need(len({(r['cadence']['api'],r['cadence']['sync_interval'],r['cadence']['flags'])
                      for r in results[n:]})==1,'different DXGI settings')
        if records[0]['tail_version']>=3:
            for i,(kind,stats) in enumerate(out['timing'].items()):
                stats['generation_wall']=generation_distribution(
                    (paths[n+i],paths[-i-1]),kind,out['frames'],records[0]['tail_version'],
                    budgets=bool(set(cap).intersection(probe.SHARED)))
    return out

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--captures',type=Path,nargs='+',required=True)
    parser.add_argument('--timings',type=Path,nargs='+',default=[])
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=compare(args.captures,args.timings)
    if args.output:
        with args.output.open('x') as out:out.write(json.dumps(result,indent=2)+'\n')
    print('PASS captures',list(result['images']))
    for k,r in result.get('timing',{}).items():
        print(k,*(f"{key}={r[key]['mean']:.4f}" for key in STATS))
