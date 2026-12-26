"""Check provenance, image hashes and GPU time for paired Metal tests."""
import json
import math
import re
import statistics
import sys
from pathlib import Path

from lite import DISPLAY, SHA, SDK, CROSS, MAPPING, digest, need

MODES={'performance':[1720,720], 'balanced':[2024,847],
       'quality':[2293,960], 'ultraperf':[1146,480]}
HASHES=['reset','steady','motion','zero_mv']


def verify(report,manifest,samples):
    need(report['graph_sha256']==digest(manifest),'manifest mismatch')
    graph=json.loads(manifest)
    need((graph['sdk'],graph['mapping'],graph['cross'],graph['sha256'])==(SDK,MAPPING,CROSS,SHA),
         'unknown asset version')
    need(graph['lowering']==report['lowering'] and report['model']==graph['networks']['lite']['id']=='FSR4L-i8',
         'unexpected upscaler')
    need(report['device'] and report['metalFX_loaded'] is False and report['pipelines']==14,
         'missing runtime evidence')
    need(report['display']==list(DISPLAY) and set(report['variants'])==MODES.keys(),'missing mode')
    for mode,size in MODES.items():
        v=report['variants'][mode]
        need(v['input']==size and v['passes']==10 and v['warmup']==5,'unexpected workload')
        times=v['gpu_ms']
        passes=v['isolated_pass_median_ms']
        need(len(times)==samples and samples>0 and len(passes)==10,'incomplete timings')
        need(all(type(t) in (float,int) and math.isfinite(t) and t>0 for t in times+passes),'bad timestamp')
        need(statistics.median(times)==v['median_gpu_ms'] and
             sorted(times)[math.ceil(.95*samples)-1]==v['p95_gpu_ms'],'incorrect statistics')
        hashes=[v[k+'_rgba16f_sha256'] for k in HASHES]
        need(all(re.fullmatch('[a-f0-9]{64}',s) for s in hashes) and len(set(hashes))==4,'invalid temporal results')
        need(v['reset_bit_exact'] is True and math.prod(DISPLAY)//100<v['changed_pixels_without_inner_weights']<=math.prod(DISPLAY)
             and math.isfinite(v['mean_abs_rgb_change']) and v['mean_abs_rgb_change']>0,'failed controls')
        for key in ('gradient_mae_rg','flipped_gradient_mae_rg','steady_gradient_mae_rg'):
            need(0<=v[key]<.02,'unexpected gradient error')


def compare(a,b,expected=('direct','short')):
    need(a['device']==b['device'] and (a['lowering'],b['lowering'])==expected,'mismatched runs')
    results={}
    for mode in MODES:
        x,y=(report['variants'][mode] for report in (a,b))
        for key in HASHES:
            name=key+'_rgba16f_sha256'
            need(x[name]==y[name],mode+' changed '+name)
        need(x['changed_pixels_without_inner_weights']==y['changed_pixels_without_inner_weights'],'control mismatch')
        need(len(x['gpu_ms'])==len(y['gpu_ms']),'different history lengths')
        results[mode]={expected[0]+'_ms':x['median_gpu_ms'],expected[1]+'_ms':y['median_gpu_ms'],
                       'saved_ms':x['median_gpu_ms']-y['median_gpu_ms']}
    return results


def check_motion(pair,ref,opt):
    need(pair['graph_sha256']==ref['graph_sha256'] and pair['candidate_sha256']==opt['graph_sha256'],
         'motion data belongs to different graphs')
    need(pair['model']==ref['model'] and pair['device']==ref['device'] and pair['display']==list(DISPLAY)
         and pair['metalFX_loaded'] is False and set(pair['variants'])==MODES.keys(),'wrong motion run')
    for mode,size in MODES.items():
        v=pair['variants'][mode]
        hashes=v['matched_rgba16f']
        need(v['input']==size and len(hashes)==len(set(hashes))==12 and
             all(re.fullmatch('[a-f0-9]{64}',s) for s in hashes),'missing motion comparisons')
        need(v['matched_history']==v['matched_recurrent']==12 and v['matched_tensor_planes']==8,
             'incomplete temporal and tensor checks')


def matrix_results(base,n):
    reports={}
    for kind in ('direct','guarded','matrix'):
        report=json.loads((base/(kind+'.json')).read_bytes())
        manifest=(base/kind/'graph.json').read_bytes()
        verify(report,manifest,n)
        need(report['lowering']==kind,'wrong variant')
        graph=json.loads(manifest)
        if kind!='direct':
            need(graph['base_sha256']==reports['direct']['graph_sha256'],'different source graphs')
            stages=['pass1','pass2','pass3','post'] if kind=='matrix' else []
            need(graph['stages']==stages,'partial specialization')
            for preset in ('standard','ultra'):
                plan=graph['networks']['lite'][preset]
                need(plan['dispatch'][9]==([215,90] if stages else [108,45]),'wrong output tile count')
        reports[kind]=report
    compare(reports['direct'],reports['guarded'],('direct','guarded'))
    ref,opt=reports['guarded'],reports['matrix']
    check_motion(json.loads((base/'parity.json').read_bytes()),ref,opt)
    results=compare(ref,opt,('guarded','matrix'))
    for mode,v in results.items():
        data=opt['variants'][mode]
        v.update(p95_ms=data['p95_gpu_ms'],max_ms=max(data['gpu_ms']),
                 speedup=v['guarded_ms']/v['matrix_ms'])
    return results


if __name__=='__main__':
    base=Path(sys.argv[1])
    n=int(sys.argv[2])
    if sys.argv[3:]==['--matrix']:
        print(json.dumps(matrix_results(base,n),indent=2))
        sys.exit(0)
    runs=[]
    for kind in ('direct','short'):
        report=json.loads((base/(kind+'.json')).read_bytes())
        verify(report,(base/kind/'graph.json').read_bytes(),n)
        runs.append(report)
    print(json.dumps(compare(*runs),indent=2))
