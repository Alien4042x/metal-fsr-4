"""Verify an ordered comparison on the unmodified Cube A schedule, with an optional reverse repeat."""
import argparse
import json
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
from early import DLL,OUT,app,need,route,swap,verify_stage,verify_trace


def compare(names,control_mode=3):
    need(len(names) in (6,10) and len(set(names))==len(names),'supply two captures and ABBA or ABBA BAAB')
    order='ABBA' if len(names)==6 else 'ABBABAAB'
    result=dict(schedule='AAAA',order=names[2:],control_mode=control_mode,candidate_mode=4,
                measurement='Scripted camera input to DXGI observation in ms, no physical mouse or scanout',
                workload='4 x 96 Performance, 48 then 56 steps twice, exclude first 8 and last 2',
                captures={},runs={},pooled={})
    groups={'A':[],'B':[]}
    with route(True),patch.object(swap,'DLL',DLL):
        for i,(name,variant) in enumerate(zip(names,'AB'+order)):
            path=app.run_dir(name,'smoke-runs')
            early=variant=='B'
            mode=4 if early else control_mode
            cfg=swap.measure(path,'A',mode,'default',i<2)
            need(json.loads((path/'swap.json').read_text())==cfg,'raw data and run report disagree')
            env=json.loads((path/'check.json').read_text())['environment']
            need(env['METAL_FG_EARLY_RECORD']==str(int(early)) and env['METAL_FG_HANDOFF']=='last',
                 'different recording or Metal policy')
            if not i:
                result['swap']=cfg['swap']
                result['hashes']={k:v for k,v in cfg['hashes'].items() if k not in ('scene','scene_source')}
            need(result['swap']==cfg['swap'] and result['hashes'].items()<=cfg['hashes'].items(),
                 'changed provider or DXGI')
            trace=(path/'dxgi.log').read_text()
            recording=verify_trace(trace,early,24 if i<2 else 384)
            signals=verify_stage(trace,False)
            if i<2:
                result['captures'][variant]=dict(name=name,metadata=cfg['triplet'],recording=recording)
                if early:
                    need(any(r[0]==cfg['triplet']['generated_id'] for r in recording['samples']),
                         'measured generated frame did not use early recording')
                continue
            if i==2:result['hlsl']=cfg['hashes']['scene_source']
            need(result['hlsl']==cfg['hashes']['scene_source'],'workload shader mismatch')
            need(signals['warm_samples']==(6 if mode==4 else 0),'missing Metal samples')
            samples=swap.lead.analyze(path,'AAAA',96,stress=True)['A']
            need(len(samples)==344 and all(row['stop_n'] for row in cfg['by_steps'].values()),
                 'missing inputs or camera stops')
            groups[variant].extend(samples)
            result['runs'][name]=dict(variant=variant,by_steps=cfg['by_steps'],handoff=signals,recording=recording)
    a,b=result['captures'].values()
    need(a['metadata']==b['metadata'],'capture mismatch')
    for k,data in groups.items():
        result['pooled'][k]=swap.workload(data)
    need(sum(r['handoff']['released'] for r in result['runs'].values() if r['variant']=='B')>0,
         'no observed release by Metal past warmup')
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('runs',nargs='+',help='control and early captures, then ABBA and optional BAAB stress runs')
    cli.add_argument('--control-mode',type=int,choices=(3,4),default=3)
    args=cli.parse_args()
    report=compare(args.runs,args.control_mode)
    target='early-comparison.json' if args.control_mode==3 else 'early-isolated.json'
    (OUT/target).write_text(json.dumps(report,indent=2)+'\n')
    for key,rows in report['pooled'].items():
        for load,row in rows.items():
            print(key,load,{k:row[k] for k in ('n','real_fps','dxgi_fps','first','real','stop','stop_p95',
                                                'stop_n','reverse','p95_gap','uniform_event_mean')})
