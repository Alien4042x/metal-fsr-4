"""Pair each timestamp bracket with the same worker's completion and Metal times."""
import argparse
import json
import math
from pathlib import Path
from statistics import median
from overlap_report import markers, require, timings, summarize, presentation


def decode(records, count):
    require(len(records)==2*count, 'missing timestamp group')
    result=[]
    prev=0
    for seq,row in enumerate(records,count+1):
        require(int(row['seq'])==seq,'sequence mismatch')
        f=int(row['freq'])
        ts=[int(row[f't{i}']) for i in range(6)]
        require(f>0 and ts==sorted(ts) and ts[0]>=prev and ts[5]>ts[0],'invalid queue clock')
        prev=ts[-1]
        intervals=[1000*(b-a)/f for a,b in zip(ts,ts[1:])]
        for i,k in enumerate(('head_ms','mid_ms','tail_ms')):
            require(abs(float(row[k])-intervals[2*i])<1e-5,'timestamp disagreement')
        result.append(dict(zip(('head_dx','gap_early','mid_dx','gap_late','tail_dx'),intervals)))
    return result


def report(path,count,trim):
    require(0<=trim<count,'trim')
    rows=timings(path,count,True,True,True)
    trace=(path/'dxgi.log').read_text()
    require('STAMP_INVALID' not in trace and 'STAMP_UNAVAILABLE' not in trace,'unreliable stamps')
    stamps=decode(markers(trace,'STAMP'),count)
    worker=[r for r in rows if r['mode']=='worker']
    require(len(worker)==len(stamps),'unexpected worker count')
    for r,s in zip(worker,stamps):
        r.update(s)
        r['dx_brackets']=s['head_dx']+s['mid_dx']+s['tail_dx']
        r['between_brackets']=s['gap_early']+s['gap_late']
        r['beyond_brackets']=r['total']-r['dx_brackets']-r['between_brackets']
        r['gaps_minus_metal']=r['between_brackets']-r['gpu']
        r['pre_submit']=r['fg_full']-r['total']
        r['outside_brackets_and_metal']=r['total']-r['gpu']-r['dx_brackets']
        require(r['beyond_brackets']>=-0.1 and r['gaps_minus_metal']>=-0.1,'incompatible clocks')
    sample=[r for r in worker if r['local']>=trim]
    fields=['gpu','dx_brackets','gaps_minus_metal','beyond_brackets','pre_submit','fg_full']
    result=summarize(rows,trim)
    result['means']={k:sum(r[k] for r in sample)/len(sample) for k in fields}
    result['delivery']=presentation(path,rows,trim)
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('path',type=Path)
    cli.add_argument('--count',type=int,required=True)
    cli.add_argument('--trim',type=int,required=True)
    args=cli.parse_args()
    print(json.dumps(report(args.path,args.count,args.trim),indent=2))
