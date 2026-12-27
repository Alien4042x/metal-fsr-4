"""Measure D3D12 and Metal boundaries separately from uninstrumented latency runs."""
import argparse
import json
import os
import subprocess
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
import compare_sdk as sdk
from compare_sdk import app, camera, kcd, need, OUT, PROJECT, route
import build_cube
from swap import inventory
import lead
import transfer_timeline

PAIR=OUT/'bridge-profile'
DLL=OUT/'stamps.dll'


def build():
    sdk.inputs()
    build_cube.build(PAIR,kcd=True,stamps=True,sdk240=OUT/'sdk')
    subprocess.run(['sh','experimental/fg401/game/build.sh','.local/fg402/stamps.dll'],
            cwd=PROJECT,env=dict(os.environ,WF_FG401_ASYNC_BUILD='1',WF_FG401_QUEUE_STAMPS='1',
                                 WF_FG402_CUBE='1'),check=True)


def run(name,method,pacing,dry):
    with route(True),patch.object(sdk,'PAIR',PAIR):
        camera.stress_test(name,DLL,PAIR,dry,3,method,pacing,timeline=True)
        if dry:return
        folder=app.run_dir(name,'smoke-runs')
        sdk.verify_provider(folder,True)
        data=json.loads((folder/'lead.json').read_text())
        game=lead.separate_hud((folder/'game.log').read_text(errors='replace'))
        dxgi=(folder/'dxgi.log').read_text()
        need(data['transfer_ms']==transfer_timeline.summarize(game,dxgi,384,96)
             and data['order']==method*4 and data['fg']=='4.0.2' and data['dxgi']==app.sha(DLL),
             'inconsistent bridge report')
        print(inventory(game))
        for key in ('48','56'):
            print(key,data['gpu_intervals_ms'][key]['median'],data['transfer_ms'][key]['median'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--method',choices=['A','Q'],default='A')
    cli.add_argument('--pacing',choices=['default','set-a','set-b','fence'],default='default')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    if args.name=='build':build()
    else:run(args.name,args.method,args.pacing,args.dry_run)
