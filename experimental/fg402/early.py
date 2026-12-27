"""Use the game's original submission order in Cube and vary only the DXGI path."""
import argparse
import json
import re
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
import swap
from swap import app, camera, need, OUT, PAIR, route, smoke

DLL=OUT/'early.dll'


def late_overlay(source):
    # A real backbuffer write after the recognized HUD list, before Present.
    # Keep it out of the performance fixture. The extra test Present must not
    # consume a registered command list or advance the backbuffer.
    key='list->SetMarker(0,"reuse",6);'
    need(source.count(key)==1,'missing late submission')
    return source.replace(key, r'''
  check(swap->Present(0,DXGI_PRESENT_TEST),"test present");
  need(swap->GetCurrentBackBufferIndex()==i,"test consumed a buffer");
  barrier(back[i],D3D12_RESOURCE_STATE_PRESENT,D3D12_RESOURCE_STATE_RENDER_TARGET);
  auto lateRtv=rtv->GetCPUDescriptorHandleForHeapStart();lateRtv.ptr+=i*rtvStep;
  const D3D12_RECT rect{128,128,192,192};
  const float tint[]={1,0,1,1};
  list->ClearRenderTargetView(lateRtv,tint,1,&rect);
  barrier(back[i],D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_STATE_PRESENT);
  puts("LATE_OVERLAY test=1");'''+key)


def verify_overlay(folder):
    need((folder/'game.log').read_text(errors='replace').count('LATE_OVERLAY test=1')==24,
         'incomplete late overlay test')
    meta=json.loads((folder/'triplet/triplet.json').read_text())
    need(meta['width']==3440 and meta['row_bytes']==3440*4 and meta['format']==28,'unexpected pixel format')
    for kind in ('current','previous','clean_current','clean_previous','generated'):
        data=(folder/'triplet'/(kind+'.raw')).read_bytes()
        need(len(data)==meta['row_bytes']*meta['height'],'short capture')
        # A small inset avoids filtering differences on the rectangle edge.
        n=sum(data[p:p+3]==b'\xff\x00\xff' for y in range(136,184)
              for p in range((y*3440+136)*4,(y*3440+184)*4,4))
        need(n==(0 if kind.startswith('clean') else 48*48),f'mismatched late overlay in {kind}: {n}')


def verify_trace(trace,enabled,frames):
    rows=re.findall(r' EARLY_FG id=(\d+) recorded=(\d+) submitted=(\d+) record_us=(\d+) lead_us=(\d+)$',trace,re.M)
    need(len(rows)==trace.count(' EARLY_FG ') and ' ERROR ' not in trace and ' EARLY_CANCEL ' not in trace
         and ' EARLY_SKIP ' not in trace and ' ASYNC_FALLBACK ' not in trace,'early recording failed')
    need(bool(rows)==enabled,'unexpected DXGI recording mode')
    prev=0
    for row in rows:
        frame,recorded,submitted,duration,lead=map(int,row)
        need(prev<recorded==submitted<=frame<frames and duration>0,'unpaired early submission')
        prev=submitted
    totals=re.findall(r' EARLY_TOTAL recorded=(\d+) submitted=(\d+)$',trace,re.M)
    need(len(totals)==trace.count(' EARLY_TOTAL ')==int(enabled),'missing or duplicate early totals')
    total=0
    if enabled:
        recorded,total=map(int,totals[0])
        need(prev<=recorded==total<frames,'invalid early totals')
    return dict(submitted=total,samples=[list(map(int,r)) for r in rows])


def verify_stage(trace,first):
    rows=re.findall(r' INPUT_STAGE id=(\d+) signal=first completed=([01])$',trace,re.M)
    signals=re.findall(r' INPUT_HANDOFF id=(\d+) value=(\d+) released=([01])$',trace,re.M)
    need(len(rows)==trace.count(' INPUT_STAGE ') and bool(rows)==first,'wrong Metal stage')
    if first:
        need([i for i,_ in rows]==[i for i,_,_ in signals] and
             all(done=='1' or hit=='0' for (_,done),(_,_,hit) in zip(rows,signals)),
             'unconfirmed first Metal handoff')
    warm=[int(hit) for seq,value,hit in signals if int(seq)>=60]
    return dict(warm_samples=len(warm),released=sum(warm))


def run(args):
    base=smoke.prepare
    def stage(*params):
        fx,prefix,env=base(*params)
        env['METAL_FG_EARLY_RECORD']=str(int(args.early))
        env['METAL_FG_HANDOFF']='first' if args.first else 'last'
        return fx,prefix,env
    with patch.object(smoke,'prepare',stage), patch.object(swap,'DLL',DLL):
        if args.reject:
            with route(True):
                camera.run(args.name,DLL,PAIR,args.dry_run,reject=True)
        else:
            scene=camera.scene
            with patch.object(camera,'scene',(lambda src:late_overlay(scene(src))) if args.late_ui else scene):
                swap.run(args)
    if args.dry_run:return
    folder=app.run_dir(args.name,'smoke-runs')
    cfg=json.loads((folder/'check.json').read_text())
    need(cfg['environment']['METAL_FG_EARLY_RECORD']==str(int(args.early)) and
         cfg['dxgi']==app.sha(DLL) and not cfg['visible'],'unexpected DXGI configuration')
    trace=(folder/'dxgi.log').read_text()
    recording=verify_trace(trace,args.early,cfg['frames'])
    signal=verify_stage(trace,args.first)
    if args.late_ui:
        verify_overlay(folder)
        if args.early:
            frame=json.loads((folder/'triplet/triplet.json').read_text())['generated_id']
            need(any(r[0]==frame for r in recording['samples']),'early path not captured')
    print('DXGI recorded before Present',recording['submitted'],'Metal',signal)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--early',action='store_true')
    cli.add_argument('--first',action='store_true',help='allow CPU input after the first Metal group')
    cli.add_argument('--late-ui',action='store_true',help='add another overlay after the HUD in a capture')
    cli.add_argument('--mode',choices=(3,4),type=int,default=3)
    cli.add_argument('--dry-run',action='store_true')
    kind=cli.add_mutually_exclusive_group()
    kind.add_argument('--capture',action='store_true')
    kind.add_argument('--reject',action='store_true')
    cli.set_defaults(method='A',pacing='default',verify=False)
    args=cli.parse_args()
    need(not args.late_ui or args.capture,'late UI requires --capture')
    need(not args.first or (args.mode==4 and not args.reject),'first handoff requires mode 4')
    run(args)
