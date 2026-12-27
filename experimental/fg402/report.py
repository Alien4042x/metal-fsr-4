"""Recheck Cube captures and pool ABBA stress runs with an optional BAAB repeat."""
import argparse
import json
import sys

sys.dont_write_bytecode=True
from compare_sdk import app, camera, kcd, need, OUT, route, smoke, verify_provider
from versions import SDK
import lead
import reference


def verify_run(folder,current,dll,count,queue_mode=3):
    verify_provider(folder,current)
    record=json.loads((folder/'check.json').read_text())
    env=record['environment']
    need(record['frames']==count and record['visible'] is False
         and record['dxgi']==app.sha(dll) and record['tail']['game.dylib']==app.sha(kcd.PIN)
         and env['METAL_FG401_CAMERA']=='kcd2' and env['METAL_FG401_LATENCY']==str(queue_mode)
         and env['METAL_FG401_UI_CORRECTION']=='1', 'different Cube configuration')
    log=(folder/'game.log').read_text(errors='replace')
    trace=(folder/'dxgi.log').read_text()
    camera.fixture.samples(trace,log)
    need(f'PASS direct_ffx_cube frames={count} captures=0' in log,'incomplete scene')
    rows=smoke.rows(folder/'cadence.csv',count)
    for i,row in enumerate(rows,1):
        need(row['mode']==('amd402' if current else 'amd401')
             and all(int(row[k])==i for k in ('game_ok','generated','captured','queue_copies'))
             and all(int(row[k])==0 for k in ('other_status','failures','missing')),
             f'incomplete presentation at {folder.name} input {i}')
    if count==camera.COUNT:
        camera.check_samples(log,trace)
    hashes={k:record[k] for k in ('loader','native','provider','driver','dxgi','scene')}
    hashes['scene_source']=app.sha(folder/'fixture/scene_ffx_gamepath.hlsl')
    return hashes


def workload(points):
    return {str(steps):lead.describe([p for p in points if p['i']//96%2==phase])
            for phase,steps in enumerate((48,56))}


def split_runs(names):
    need(len(names) in (7,11) and len(names)==len(set(names)),
         'need distinct capture401, capture402, reference402, ABBA and optional BAAB runs')
    order='ABBA' if len(names)==7 else 'ABBABAAB'
    return tuple([name for name,label in zip(names[3:],order) if label==target] for target in 'AB')


def report(names):
    left_runs,right_runs=split_runs(names)
    a,b,ref=[app.run_dir(name,'smoke-runs') for name in names[:3]]
    output=dict(sdk=SDK,upscaler='4.1.2 FSR4L-i8',swapchain='3.1.7',display=[3440,1440],
                render=[1720,720],sharpness=.7,queue_mode=3,stress_order=names[3:],
                units='DXGI observations, synthetic camera stops in milliseconds',
                blocks='4 x 96, 48/56 steps alternating, exclude first 8 and last 2 per block',
                captures={},versions={})
    for current,folder,runs in ((False,a,left_runs),(True,b,right_runs)):
        with route(current) as dll:
            version=smoke.ML_VERSION
            hashes=verify_run(folder,current,dll,camera.COUNT)
            info=reference.triplet.verify(folder/'triplet')
            need(not info['all_black'] and not info['identical_rgb'],'invalid triplet')
            output['captures'][version]=dict(name=folder.name,**info)
            samples=[]
            data=dict(hashes=hashes,runs={},originals=0,generated=0)
            for name in runs:
                run=app.run_dir(name,'smoke-runs')
                h=verify_run(run,current,dll,384)
                need(all(h[k]==hashes[k] for k in hashes if k not in ('scene','scene_source')),'different runtime')
                camera.verify_stress(run)
                lead.check_policy((run/'dxgi.log').read_text(),3)
                points=lead.analyze(run,'AAAA',96,stress=True)['A']
                metrics=workload(points)
                saved=json.loads((run/'lead.json').read_text())
                need(saved['fg']==version and saved['queue_mode']==3 and metrics==saved['by_steps'],
                     'saved results disagree with raw data')
                if samples:
                    need(data['stress_scene']==h['scene_source'],'different stress scene')
                data['stress_scene']=h['scene_source']
                data['runs'][run.name]=metrics
                data['originals']+=384
                data['generated']+=384
                samples.extend(points)
            data['pooled']=workload(samples)
            output['versions'][version]=data
            if current:
                verify_provider(ref,True,reference=True)
                reference.check(ref,folder)
                r=json.loads((ref/'comparison.json').read_text())
                output['reference']=dict(name=ref.name,**{k:v for k,v in r.items() if not isinstance(v,dict)})
    left,right=output['versions'].values()
    need(all(left['hashes'][k]==right['hashes'][k] for k in ('loader','native')),'different upscaler')
    need(left['stress_scene']==right['stress_scene'],'different workload')
    l,r=[c['metadata'] for c in output['captures'].values()]
    need(all(l[k]==r[k] for k in l if k!='generated_sha256'),'different image inputs')
    output['identical_generated_rgba']=l['generated_sha256']==r['generated_sha256']
    return output


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('names',nargs='+',help='capture401 capture402 reference402, four stress runs ABBA, optional BAAB')
    report_data=report(cli.parse_args().names)
    (OUT/'comparison.json').write_text(json.dumps(report_data,indent=2)+'\n')
    for version,entry in report_data['versions'].items():
        print(version,entry['pooled']['56'])
    print('identical_generated_rgba',report_data['identical_generated_rgba'])
