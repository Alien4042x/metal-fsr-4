"""Compare matched Cube ABBA runs. Keep the triplet out of timed samples."""
import argparse
import contextlib
import io
import json
import math
import statistics
from pathlib import Path
from unittest.mock import patch

import numpy as np
import lite412
import pacing
from lite412 import need
from response import fixture


def hud(run):
    folder=run/'triplet'
    info=json.loads((run/'latency.json').read_text())
    cfg=json.loads((run/'check.json').read_text())
    base=fixture.app.PROJECT/'.local/fsr412'
    need(info['temporal']=='lite412' and info['triplet'] and
         cfg['native']==fixture.app.sha(base/'cube/native.dylib'),'wrong diagnostic path')
    with patch.object(fixture.smoke,'COUNT',info['count']),contextlib.redirect_stdout(io.StringIO()):
        results=fixture.verify(run,diagnostics=True)['triplet']
    native=lite412.measure((run/'game.log').read_text(errors='replace'),fixture.smoke.QUALITY_PROFILES,
                           info['count'],fixture.app.sha(base/'matrix/graph.json'))
    need(native==info['upscaler'],'wrong diagnostic upscaler')
    m=results['metadata']
    need((m['width'],m['height'],m['format'])==(3440,1440,28),'wrong capture format')
    need(not results['all_black'] and not results['identical_rgb'],'invalid triplet')
    # Rectangle from steady.cpp paintMenu. Compare RGB only, as the FG
    # surface has a separate alpha convention from the upscaler output.
    frames=[np.memmap(folder/(name+'.raw'),dtype=np.uint8,mode='r',shape=(1440,3440,4))
            for name in ('previous','generated','current')]
    colors=[[128,204,255],[41,56,82],[10,13,20]]
    for frame in frames:
        need(frame[[600,340,205],[2620,2620,2510],:3].tolist()==colors,'missing test HUD')
    panel=np.s_[144:1180,2408:3336,:3]
    need(all(np.array_equal(frames[0][panel],im[panel]) for im in frames[1:]),'changed HUD panel')
    results.update(panel_rgb_equal=True,panel_pixels=1036*928,native_frames=native['native_frames'],
                   alpha_values=[np.unique(im[...,3]).tolist() for im in frames])
    return results


def summarize(paths):
    need(len(paths)==4 and len({p.resolve() for p in paths})==4,'need four distinct runs')
    variants=('combo','lite412','lite412','combo')
    values,ids,times,rows={},{},{},[]
    ref=None
    base=fixture.app.PROJECT/'.local/fsr412'
    for path,kind in zip(paths,variants):
        ev,key,blocks=pacing.read(path)
        need(key[0]==kind and list(blocks)==['B'],'expected ABBA with schedule B')
        need(ref is None or ref==(ev,key[3:]),'different scene, FG, schedule or timing')
        ref=(ev,key[3:])
        need(ids.setdefault(kind,key[:3])==key[:3],'upscaler changed within pair')
        data=json.loads((path/'latency.json').read_text())
        cfg=json.loads((path/'check.json').read_text())
        env=cfg['environment']
        need('D3DM_ENABLE_METALFX' not in env and not data['replay'] and data['clouds']==48,'fixture drift')
        lite=kind=='lite412'
        log=(path/'game.log').read_text(errors='replace')
        if lite:
            need('METAL_FSR4_NEURAL_HEIGHT' not in env and key[1]==fixture.app.sha(base/'cube/native.dylib')
                 and key[2]==fixture.app.sha(base/'cube/rcas.metal'),'wrong Lite library or shader')
        else:
            need(env.get('METAL_FSR4_NEURAL_HEIGHT')=='720' and
                 log.count('NATIVE_NEURAL_CAP source=3440x1440 neural=1720x720')==5,'wrong baseline')
        count=data['count']
        native=lite412.measure(log,fixture.smoke.QUALITY_PROFILES,count,
                               fixture.app.sha(base/'matrix/graph.json') if lite else None)
        need(not lite or native==data['upscaler'],'stale native result')
        samples=[float(line.split('gpu_ms=')[1]) for line in log.splitlines() if line.startswith('DLL_NATIVE_FRAME ')]
        block=blocks['B']
        need(len(samples)==native['native_frames'] and len(block)==native['performance_samples'],'bad pairing')
        times.setdefault(kind,[]).extend(samples[p['i']] for p in block)
        values.setdefault(kind,[]).extend(block)
        rows.append(dict(name=path.name,kind=kind,inputs=count*5,presents=count*10,
                         native=native,stats=pacing.describe(block)))
    totals={}
    for kind,points in values.items():
        ms=times[kind]
        totals[kind]=dict(**pacing.describe(points),upscaler_median_ms=round(statistics.median(ms),3),
                          upscaler_p95_ms=round(sorted(ms)[math.ceil(.95*len(ms))-1],3))
    return dict(runs=rows,performance=totals,versions=ids)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths',nargs=4,type=Path)
    parser.add_argument('--diagnostic',required=True,type=Path)
    args=parser.parse_args()
    result=summarize(args.paths)
    result['triplet']=hud(args.diagnostic)
    print(json.dumps(result,indent=2))
