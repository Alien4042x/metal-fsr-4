"""Compare input policies at matched settings. Never infer spacing from merged polls."""
import argparse
import csv
import json
import math
from pathlib import Path
import statistics
import response

need=response.need


def groups(points,count,schedule):
    width=count//len(schedule)
    need(width>=16 and count==width*len(schedule),'short or unequal camera blocks')
    split={c:[] for c in sorted(set(schedule))}
    for p in points:
        i=p['i']
        if not 8<=i%width<width-2:
            continue
        method=schedule[(i%count)//width]
        need(method==p.get('method','A'),'wrong camera block')
        split[method].append(p)
    for mode,block in split.items():
        need(len(block)==2*(width-10)*schedule.count(mode),'incomplete Performance blocks')
    return split


def observation(folder,rows):
    with (folder/'queries.csv').open() as f:
        queries=list(csv.DictReader(f))
    need(len(queries)==len(rows),'incomplete poll instrumentation')
    fields='i initial recheck sleep q1 gap1 q2 gap2'.split()
    for i,(query,r) in enumerate(zip(queries,rows)):
        need(set(query)==set(fields) and all(v and v.isdigit() for v in query.values()),'missing timing')
        q={k:int(v) for k,v in query.items()}
        need(q['i']==int(r['i'])==i and q['initial']+q['recheck']+q['sleep']<=
             int(r['released'])-int(r['returned']),'poll timing mismatch')
    return queries


def describe(points):
    need(points and sum(p['merged'] for p in points)<.05*len(points),'unresolved pairs')
    result=response.metrics(points)
    deltas=[abs(p['to_original']-p['to_generated']) for p in points if not p['merged']]
    def med(k):
        return round(statistics.median(p[k] for p in points),3)
    result.update(pre_input_ms=med('before_sample'),whole_ms=med('whole'),
                  median_to_generated=med('to_generated'),median_to_original=med('to_original'),
                  p95_difference_ms=round(sorted(deltas)[math.ceil(.95*len(deltas))-1],3),
                  p95_poll_ms=round(sorted(p['poll'] for p in points)[math.ceil(.95*len(points))-1],3))
    need(result['p95_poll_ms']<=4,'poller ran too slowly to measure spacing')
    return result


def read(folder):
    evidence,key,points=response.read(folder)
    info=json.loads((folder/'latency.json').read_text())
    with (folder/'latency.csv').open() as f:
        rows=list(csv.DictReader(f))
    queries=observation(folder,rows)
    for p in points:
        q=queries[p['i']]
        p['poll']=max(int(q['q'+j])+int(q['gap'+j]) for j in ('1','2'))/1000
        p.setdefault('before_sample',0)
        p['whole']=p['second']+p['before_sample']
    return evidence,key,groups(points,info['count'],info.get('schedule','A'))


def compare(paths):
    need(len(set(p.resolve() for p in paths))==len(paths)>0,'duplicate runs')
    result={}
    pooled={}
    fingerprint=None
    for path in paths:
        evidence,key,blocks=read(path)
        # Only the order of the camera schedules and the pacing choice may differ.
        schedule=evidence[-2] or 'A'
        evidence[-2]=sorted(schedule)
        if fingerprint is None:
            fingerprint=(evidence,key[:-1])
        need(fingerprint==(evidence,key[:-1]),'different fixture, shader or camera policy')
        result[path.name]={}
        for mode,values in blocks.items():
            label=key[-1]+'_'+mode
            result[path.name][label]=describe(values)
            pooled.setdefault(label,[]).extend(values)
    return dict(runs=result,totals={k:describe(v) for k,v in pooled.items()})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths',nargs='+',type=Path)
    print(json.dumps(compare(parser.parse_args().paths),indent=2))
