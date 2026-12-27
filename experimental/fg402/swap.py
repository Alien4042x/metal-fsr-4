"""Measure the SDK 2.4.0 HWND swapchain, with the same 4.0.2 ML renderer throughout."""
import argparse
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
from compare_sdk import app, camera, kcd, need, OUT, PAIR, route, smoke
from report import verify_run, workload
import lead
import triplet
import waitable

DLL=OUT/'swap.dll'


def inventory(log):
    def one(pattern):
        matches=re.findall('^'+pattern+'$',log,re.M)
        need(len(matches)==1,'missing or duplicate swapchain record '+pattern)
        return matches[0]
    count,active,abi=one(r'SWAP_LIST rc=0 count=(\d+) active=([0-9a-f]{16}) abi=([0-9a-f]+)')
    need(abi=='1000000' and 0<int(count)<=16 and one(r'SWAP_READ rc=0 count=(\d+)')==count,'invalid swapchain count or ABI')
    rows=re.findall(r'^SWAP_OPTION id=([0-9a-f]{16}) name=(.+)$',log,re.M)
    providers=dict(rows)
    need(len(providers)==len(rows)==int(count)==log.count('SWAP_OPTION ') and
         providers.get(active)==one(r'FG_PACING_SWAPCHAIN query=0 version=(\S+)'),'wrong active swapchain')
    limit=one(r'SWAP_LIMIT desc=00000000 buffers=(\d+) flags=([a-f0-9]+) latency_hr=([a-f0-9]{8}) max=(\d+)')
    return dict(providers=providers,active=active,abi=abi,buffers=int(limit[0]),flags=limit[1],
                latency_hr=limit[2],max_latency=int(limit[3]) if limit[2]=='00000000' else None)


def ordered_capture(source):
    # Reuse the stress renderer submission edits while keeping the original
    # deterministic scene and view trajectory for byte comparisons.
    helper=Path(lead.__file__).with_name('preinput.hpp').read_text()
    helper=helper[helper.index(' void submitWithoutDrain()'):helper.index(' void skyBeforeInput()')]
    edits=[(' void frame(float angle,', ' bool asyncHud=true;\n'+helper+' void frame(float angle,'),
           *lead.camera_input.ordered_hud_edits(),*lead.early_present_edits(),
           ('bool earlyPresent=false,skipCloud=false;', 'bool earlyPresent=true,skipCloud=false;')]
    for old,new in edits:
        need(source.count(old)==1,'changed capture schedule '+old[:32])
        source=source.replace(old,new)
    return source


def measure(folder,method,mode,pacing,capture):
    count=camera.COUNT if capture else 384
    hashes=verify_run(folder,True,DLL,count,mode)
    log=(folder/'game.log').read_text(errors='replace')
    manifest=json.loads((folder/'check.json').read_text())
    need(lead.latency.pacing(log,manifest['environment'],pacing)=='3.1.7','unexpected active swapchain')
    result=dict(swap=inventory(log),method=method,mode=mode,pacing=pacing,hashes=hashes)
    if mode==0:
        result['waitable_mean_ms']=waitable.verify(log,result['swap'],count)
    else:
        need('SWAP_WAITABLE ' not in log,'unexpected waitable limiter')
    if capture:
        ordered=[line.split()[0] for line in log.splitlines() if line.startswith(('EARLY_PRESENT ','HUD_ORDERED '))]
        need(ordered==(['EARLY_PRESENT','HUD_ORDERED']*count if method=='Q' else []),'wrong capture order')
        info=triplet.verify(folder/'triplet')
        lead.check_policy((folder/'dxgi.log').read_text(),mode)
        need(not info['identical_rgb'] and not info['all_black'],'invalid triplet')
        result['triplet']=info['metadata']
    else:
        camera.verify_stress(folder,method)
        lead.check_policy((folder/'dxgi.log').read_text(),mode)
        order=camera.schedule(method)
        points=lead.analyze(folder,order,96,stress=True,pacing_mode=pacing)
        result['by_steps']=workload(points[method]) if len(method)==1 else {m:workload(v) for m,v in points.items()}
        saved=json.loads((folder/'lead.json').read_text())
        need(saved['by_steps']==result['by_steps'] and saved['queue_mode']==mode and
             saved['fg']=='4.0.2' and saved['order']==order,'mismatched timing report')
    return result


def run(args):
    with route(True):
        if not args.verify:
            if args.capture:
                need(len(args.method)==1 and args.mode in (3,4),'capture requires a single schedule and a DXGI input policy')
                scene=camera.scene
                def fixed(source):
                    result=scene(source)
                    return ordered_capture(result) if args.method=='Q' else result
                prepare=smoke.prepare
                def stage(*params):
                    fx,prefix,env=prepare(*params)
                    if args.pacing!='default':
                        env['METAL_FG_AMD_PACING']=args.pacing
                    return fx,prefix,env
                with patch.object(smoke,'prepare',stage), patch.object(camera,'scene',fixed), \
                        patch.dict(camera.SETTINGS,METAL_FG401_LATENCY=str(args.mode)):
                    camera.run(args.name,DLL,PAIR,args.dry_run,diagnostics=True)
            else:
                scene=camera.scene
                def timed(*params,**kwargs):
                    return waitable.instrument(scene(*params,**kwargs))
                with patch.object(camera,'scene',timed if args.mode==0 else scene):
                    camera.stress_test(args.name,DLL,PAIR,args.dry_run,args.mode,args.method,args.pacing)
        if args.dry_run:return
        folder=app.run_dir(args.name,'smoke-runs')
        result=measure(folder,args.method,args.mode,args.pacing,args.capture)
        (folder/'swap.json').write_text(json.dumps(result,indent=2)+'\n')
        print('Swapchain',result['swap'])
        if not args.capture:
            data=result['by_steps']
            for method,rows in ({args.method:data} if len(args.method)==1 else data).items():
                row=rows['56']
                print(args.name,method,{k:row[k] for k in ('real_fps','dxgi_fps','stop','stop_p95','p95_gap','uniform_event_mean','lead')})


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--method',choices=['A','Q','AAQQ','QQAA'],default='A')
    policy=cli.add_mutually_exclusive_group()
    policy.add_argument('--mode',choices=[3,4],type=int,default=3)
    policy.add_argument('--waitable',action='store_const',const=0,dest='mode',help='use AMD waitable signal instead of timed DXGI input hold')
    cli.add_argument('--pacing',choices=['default','set-a','set-b','fence','even'],default='default')
    cli.add_argument('--capture',action='store_true')
    choice=cli.add_mutually_exclusive_group()
    choice.add_argument('--dry-run',action='store_true')
    choice.add_argument('--verify',action='store_true')
    run(cli.parse_args())
