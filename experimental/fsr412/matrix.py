"""Specialize the verified full-size Lite graph for 32-lane Apple GPUs."""
import argparse
import importlib
import json
import re
from pathlib import Path

from lite import BASE, DISPLAY, digest, known_graph, need

STAGES={'pass1':2,'pass2':5,'pass3':7,'post':9}
GRID=[[215,90],[243,1],[54,180],[243,1],[122,1],[14,360],[122,1],[14,360],[243,1],[108,45]]
LOCAL=[(256,1),(32,1),(64,2),(32,1),(32,1),(64,1),(32,1),(64,1),(32,1),(256,1)]


def guard(source,index):
    # DX-style sentinel byte offset 128 MiB lies outside the 2160 bucket.
    # Only skip the stores for threads explicitly outside the active tensor.
    pattern=r'(?m)^(\s*)(ScratchBuffer\._m0\[uint\(\(!(_\d+)\) \? 134217728 : )'
    if index in (5,7):
        source,n=re.subn(pattern,r'\1if (\3) \2',source)
        need(n=={5:8,7:4}[index],'unrecognized padding stores')
    return source


WINOGRAD_STAGES = ('pass1','pass2','post')


def generate(base,out,stages,*,winograd=False):
    need(set(stages)<=STAGES.keys(),'unknown optimization')
    if winograd:
        need(set(stages)==STAGES.keys(),'Winograd requires the full matrix graph')
    manifest=(base/'graph.json').read_bytes()
    graph=json.loads(manifest)
    net=graph['networks']['lite']
    need(known_graph(graph) and graph['lowering']=='direct' and net['display']==list(DISPLAY)
         and net['id']=='FSR4L-i8','expected verified direct translation')
    graph['base_sha256']=digest(manifest)
    graph['lowering']='matrix' if stages else 'guarded'
    graph['stages']=sorted(stages)
    if winograd:
        graph['winograd']=list(WINOGRAD_STAGES)
        # The imported dispatch list remains a reference for the offline probe.
        # The game derives every active tensor, grid and halo from each display.
        graph['active_extents']=1
    files={}
    transforms={STAGES[s]:importlib.import_module(s).transform for s in stages}
    for mode in ('standard','ultra'):
        plan=net[mode]
        weights=(base/(mode+'.bin')).read_bytes()
        need(digest(weights)==plan['initializer_sha256'],'initializer mismatch')
        files[mode+'.bin']=weights
        need(len(plan['order'])==10 and plan['dispatch']==GRID and plan['scratch']==99820992
             and net['shifts']==[1,0,1,2,2,1,0,0,0],'unexpected graph')
        if 'post' in stages:plan['dispatch'][9]=[215,90]
        if winograd:plan['dispatch'][5]=[27,180]  # 32 x 2 low-resolution pixels
        for i,key in enumerate(plan['order']):
            name=key+'.metal'
            meta=graph['modules'][key]
            need(meta['local']==[*LOCAL[i],1],'unexpected threadgroup')
            if name in files:continue
            source=(base/name).read_bytes()
            need(digest(source)==meta['msl_sha256'],'unverified shader '+key)
            code=source.decode()
            if winograd and i in (2,5,9):
                code=transforms[i](code,key,winograd=True)
                if i==9:meta['local']=[64,1,1]  # four feature pixels per lane group
            elif i in transforms:code=transforms[i](code,key)
            else:code=guard(code,i)
            need('kernel void '+meta['entry']+'(' in code,'missing kernel '+key)
            files[name]=code.encode()
            meta['msl_sha256']=digest(files[name])
    out.mkdir()
    for name,data in files.items():(out/name).write_bytes(data)
    (out/'graph.json').write_text(json.dumps(graph,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=BASE/'direct')
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--stages',nargs='*',choices=list(STAGES),default=list(STAGES))
    parser.add_argument('--winograd',action='store_true',help='Use exact 2x2 Winograd tiles in pass1, pass2 and POST')
    args=parser.parse_args()
    generate(args.base,args.out,args.stages,winograd=args.winograd)
