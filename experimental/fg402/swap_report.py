"""Recompute SDK 2.4 Cube timings for whole runs or paired blocks within runs."""
import argparse
import json
import re
import sys

sys.dont_write_bytecode=True
from swap import app, camera, lead, measure, need, OUT, route, workload


def compare(names,paired=False):
    need(len(names) in ((6,) if paired else (6,10)) and len(names)==len(set(names)),
         'expected two captures, an ABBA run and optionally a BAAB repeat')
    variants='ABBA' if len(names)==6 else 'ABBABAAB'
    samples={'A':[],'B':[]}
    result=dict(order=names[2:],variants={'A':'A3','B':'Q3' if paired else 'Q4'},
                workload='4 x 96 Performance, 48 then 56 steps twice, exclude first 8 and last 2',
                measurement='Scripted camera input to DXGI observation in ms, no physical mouse or scanout',
                captures={},runs={},pooled={})
    with route(True):
        for i,(name,variant) in enumerate(zip(names,'AB'+variants)):
            folder=app.run_dir(name,'smoke-runs')
            method,mode=('A',3) if variant=='A' else ('Q',3 if paired else 4)
            if paired and i>=2:
                method='AAQQ' if variant=='A' else 'QQAA'
            cfg=measure(folder,method,mode,'default',i<2)
            need(json.loads((folder/'swap.json').read_text())==cfg,'stored run report mismatch')
            if i==0:
                result['swap']=cfg['swap']
                result['hashes']={k:v for k,v in cfg['hashes'].items() if k not in ('scene','scene_source')}
            need(cfg['swap']==result['swap'] and result['hashes'].items()<=cfg['hashes'].items(),
                 'different provider or executable')
            if i<2:
                result['captures'][variant]=dict(name=name,metadata=cfg['triplet'])
                continue
            if i==2:result['hlsl']=cfg['hashes']['scene_source']
            need(result['hlsl']==cfg['hashes']['scene_source'],'workload shader mismatch')
            trace=(folder/'dxgi.log').read_text()
            signals=re.findall(r'INPUT_HANDOFF id=(\d+) value=(\d+) released=([01])$',trace,re.M)
            warm=[int(hit) for seq,value,hit in signals if int(seq)>=60]
            need((mode==4 and len(warm)==6) or (mode==3 and not signals),'missing handoff samples')
            points=lead.analyze(folder,camera.schedule(method),96,stress=True)
            for key,group in points.items():
                rows=cfg['by_steps'][key] if paired else cfg['by_steps']
                need(len(group)==(172 if paired else 344) and all(x['stop_n']>0 for x in rows.values()),
                     'insufficient data')
                samples[{'A':'A','Q':'B'}[key]].extend(group)
            result['runs'][name]=dict(method=method,mode=mode,by_steps=cfg['by_steps'],
                                      sampled_handoffs=len(warm),early_releases=sum(warm))
    need(result['captures']['A']['metadata']==result['captures']['B']['metadata'],'changed captured input or output')
    if not paired:
        need(sum(r['early_releases'] for r in result['runs'].values())>0,'no Metal releases past warmup')
    for key,points in samples.items():
        result['pooled'][key]=workload(points)
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--paired',action='store_true',help='A3 Q3 captures followed by AAQQ QQAA QQAA AAQQ')
    cli.add_argument('runs',nargs='+',help='A and Q captures, then ABBA and optional BAAB stress runs')
    args=cli.parse_args()
    report=compare(args.runs,args.paired)
    target='swap-controls.json' if args.paired else 'swap-comparison.json'
    (OUT/target).write_text(json.dumps(report,indent=2)+'\n')
    for key,groups in report['pooled'].items():
        for steps,row in groups.items():
            print(key,steps,{k:row[k] for k in ('n','real_fps','dxgi_fps','first','real','stop','stop_p95','stop_n',
                                            'reverse','p95_gap','uniform_event_mean')})
