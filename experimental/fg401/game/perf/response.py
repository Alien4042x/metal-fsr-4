"""Verify, pair and aggregate the two Performance blocks of matched Cube runs."""
import argparse
import contextlib
import csv
import io
import json
import math
import hashlib
import struct
from pathlib import Path
import statistics
import sys
from unittest.mock import patch
sys.dont_write_bytecode=True
import latency

fixture,need=latency.fixture,latency.need


def build_digest(path,sha):
    """Compare local LLVM builds except the two matching linker timestamps."""
    data=path.read_bytes()
    need(hashlib.sha256(data).hexdigest()==sha and data[:2]==b'MZ','fixture binary mismatch')
    start=struct.unpack_from('<I',data,60)[0]
    need(data[start:start+4]==b'PE\0\0','missing PE header')
    count=struct.unpack_from('<H',data,start+6)[0]
    first=start+24+struct.unpack_from('<H',data,start+20)[0]
    builds=[s for s in range(first,first+40*count,40) if data[s:s+8]==b'.buildid']
    need(len(builds)==1,'missing LLVM build id')
    stamp=struct.unpack_from('<I',data,builds[0]+20)[0]+4
    need(stamp>first and data[stamp:stamp+4]==data[start+8:start+12],'linker timestamps disagree')
    return hashlib.sha256(data[:start+8]+data[start+12:stamp]+data[stamp+4:]).hexdigest()


def metrics(samples):
    def q(key,p=.5):
        vs=[s[key] for s in samples]
        return round(statistics.median(vs) if p==.5 else sorted(vs)[math.ceil(p*len(vs))-1],3)
    return dict(n=len(samples),real_fps=round(1000/statistics.mean(s['period'] for s in samples),3),
                dxgi_fps=round(2000/statistics.mean(s['pair_period'] for s in samples),3),
                first_ms=q('first'),original_ms=q('second'),p95_original_ms=q('second',.95),
                p95_worst_gap_per_pair_ms=q('max_gap',.95),median_lead=q('pending'),p95_input_period_ms=q('period',.95),
                median_wait_ms=q('wait'),waits_above_0_5ms=sum(s['wait']>.5 for s in samples),
                starts_after_wait_above_0_5ms=sum(s['late'] for s in samples),
                positive_budgets=sum(s['budget'] for s in samples),
                merged_polls=sum(s['merged'] for s in samples))


def sample(rows,count,cap,adaptive=False):
    latency.summarize(rows,cap,count,adaptive)
    data=[{k:int(v) for k,v in row.items()} for row in rows]
    points=[]
    for i,r in enumerate(data):
        if i//count not in (0,4) or not 8<=i%count<count-2:continue
        last=data[i-1]
        intervals=[r['first']-last['second'],r['second']-r['first']]
        points.append(dict(i=i,first=(r['first']-r['start'])/1000,second=(r['second']-r['start'])/1000,
                           to_generated=intervals[0]/1000,to_original=intervals[1]/1000,
                           wait=(r['released']-r['returned'])/1000,budget=int(r.get('budget',cap)>0),
                           late=int(last['released']-last['returned']>500),
                           period=(r['released']-last['released'])/1000,pair_period=sum(intervals)/1000,
                           max_gap=max(intervals)/1000,
                           pending=2*(i+1)-r['after'],merged=intervals.count(0)))
    need(all(p['period']>0 and p['pair_period']>0 for p in points) and sum(p['merged'] for p in points)<.05*len(points),
         'insufficient poll resolution')
    return points


def read(folder):
    info=json.loads((folder/'latency.json').read_text())
    cfg=json.loads((folder/'check.json').read_text())
    count=info['count']
    need(not info['triplet'] and not cfg['live_start'] and not cfg['diagnostics'],'capture or live warmup')
    with patch.object(fixture.smoke,'COUNT',count),contextlib.redirect_stdout(io.StringIO()):
        fixture.verify(folder)
    with (folder/'latency.csv').open() as f:
        rows=list(csv.DictReader(f))
    with (folder/'frames.csv').open() as f:
        scene=[(r['frame'],r['angle'],r['menu_open'],r['reset']) for r in csv.DictReader(f)]
    points=sample(rows,count,info['cap'],info.get('adaptive',False))
    need(abs(info['performance']['fps']-metrics(points)['real_fps'])<=.006,'frame rate mismatch')
    log=(folder/'game.log').read_text(errors='replace')
    mode=info.get('pacing','default')
    version=latency.pacing(log,cfg['environment'],mode)
    need(version==info.get('swapchain',version),'different swapchain in report')
    schedule=info.get('schedule')
    if schedule:
        need(cfg['environment'].get('WF_CUBE_SCHEDULE')==schedule and
             info['replay']==(cfg['environment'].get('WF_CUBE_REPLAY')=='1'),'camera policy mismatch')
        samples=latency.camera_input.validate(rows,log,schedule,count,info['replay'])
        for p in points:
            p['method'],p['before_sample']=samples[p['i']]
    else:
        need('WF_CUBE_SCHEDULE' not in cfg['environment'],'missing camera policy')
    need('FG401_ARCHIVE hits=182 misses=0 saved=0' in log,'cold shader cache')
    evidence=[cfg[k] for k in ('dxgi','loader','driver','provider','tail','profiles','frames')]
    evidence.extend([build_digest(folder/'amdxc64.dll',cfg['adapter']),
                     build_digest(folder/'fixture/profile-cube.exe',cfg['scene'])])
    evidence.extend([scene,fixture.app.sha(folder/'fixture/scene_ffx_gamepath.hlsl'),info.get('clouds',0)])
    if 'adaptive' in info:
        need(info['adaptive']==(cfg['environment'].get('WF_CUBE_LATE_INPUT')=='1'),'wrong latency policy')
    precise=info.get('precise',False)
    need(precise==(cfg['environment'].get('WF_CUBE_PRECISE')=='1') and
         log.count('CUBE_POLL precise=1')==int(precise),'unexpected DXGI poll mode')
    evidence.extend([version,precise,schedule,info.get('replay',False)])
    key=(info['temporal'],cfg['native'],info['shader'],info['cap'],info['budget_us'],info.get('adaptive',False),mode)
    return evidence,key,points


def compare(paths):
    need(len(paths)==4 and len(set(p.resolve() for p in paths))==4,'need four distinct runs')
    runs=[read(p) for p in paths]
    need(all(e==runs[0][0] for e,k,s in runs),'different scenes or FG paths')
    a,b,c,d=[k for _,k,_ in runs]
    need(a==d and b==c and a!=b,'expected A B B A')
    result=dict(runs={p.name:metrics(r[2]) for p,r in zip(paths,runs)})
    for name,i,j in [('control',0,3),('candidate',1,2)]:
        result[name]=metrics(runs[i][2]+runs[j][2])
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths',nargs=4,type=Path)
    print(json.dumps(compare(parser.parse_args().paths),indent=2))
