"""Replay the two Metal portions of an actual 4.0.2 Cube frame on M4 Pro."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

sys.dont_write_bytecode=True
import sustain
from sustain import early,swap,app,smoke,need,camera,route,PAIR
from compare_sdk import OUT,PROJECT,kcd

WORK=OUT/'gpu-work'
DLL=OUT/'sustain.dll'
TAIL=PROJECT/'experimental/fg401/tail'
FLAGS=['xcrun','clang++','-fobjc-arc','-std=c++17','-O3','-Wall','-Wextra','-Werror',
       '-arch','arm64','-framework','Foundation','-framework','Metal',
       '-DTAIL_GAME_CACHE','-DTAIL_CUBE_PINNED','-DWF_FG402_CUBE','-I',TAIL]


def build():
    WORK.mkdir(exist_ok=True)
    need(WORK.is_dir() and not WORK.is_symlink(),'unexpected work directory')
    path=WORK/'inputs'
    path.mkdir(exist_ok=True)
    need(not path.is_symlink() and not list(path.iterdir()),'use a fresh directory for tensor capture')
    subprocess.run(FLAGS+['-dynamiclib','-DFG402_SNAPSHOT='+json.dumps(str(path)),
                          TAIL/'metal.mm','-o',WORK/'snapshot.dylib'],check=True)


def capture(name,dry,*,snapshot=True,pair=PAIR):
    prepare=smoke.prepare
    def stage(*params):
        fx,prefix,env=prepare(*params)
        env.update(METAL_FG_EARLY_RECORD='1',METAL_FG_HANDOFF='park')
        return fx,prefix,env
    with route(True),patch.object(kcd,'PIN',WORK/'snapshot.dylib' if snapshot else kcd.PIN),patch.object(smoke,'prepare',stage), \
            patch.dict(camera.SETTINGS,METAL_FG401_LATENCY='4'),patch.object(swap,'DLL',DLL):
        camera.run(name,DLL,pair,dry,diagnostics=True)
        if dry:return
        folder=app.run_dir(name,'smoke-runs')
        proof=swap.measure(folder,'A',4,'default',True)
        trace=(folder/'dxgi.log').read_text()
        early.verify_trace(trace,True,24)
        sustain.verify_waits(trace,24,'park')
        need(proof['triplet']==json.loads((OUT/'early-comparison.json').read_text())['captures']['B']['metadata'],
             'reference capture differs')
        if not snapshot:
            print('Checked five image hashes')
            return
        for where,n in [('early',147),('late',35)]:
            for key,size in [('in',58397248),('out',58397248),('constants',n*1472),('weights',10657152)]:
                path=WORK/'inputs'/f'{where}-{key}.bin'
                need(path.stat().st_size==size,'wrong snapshot size')
        print('Checked frame 10 tensors and all five image hashes')



def bridge(lib):
    import ctypes as c
    class Args(c.Structure):
        _fields_=[(x,c.c_uint32) for x in ('version','length','op','frame')]+[
            (x,c.c_uint64) for x in ('weights','constants','src','dst','size')]+[
            ('gpu',c.c_double),('completed',c.c_uint32),('dispatched',c.c_uint32),
            ('mode',c.c_uint32),('firstPass',c.c_uint32),('copyIn',c.c_double),('copyOut',c.c_double)]
    need(c.sizeof(Args)==96,'unexpected Metal ABI')
    handle=c.CDLL(str(lib.resolve(strict=True)))
    fn=c.CFUNCTYPE(c.c_int32,c.c_void_p)(c.c_void_p.in_dll(handle,'__wine_unix_call_funcs').value)
    def invoke(op,**args):
        # Retain this copy of the dylib until the final call.
        _keepalive=handle
        a=Args(version=3,length=96,op=op,mode=13,**args)
        need(fn(c.byref(a))==0 and a.completed==1,'failed Metal invocation')
        return a
    return invoke


def replay(libraries,n):
    import mmap
    import statistics
    import numpy as np
    # Match the mapped 4.0.2 view used by the Wine bridge, including its
    # allocation alignment. Check outputs before collecting any timings.
    size=58397248
    need(n>0 and libraries and len(libraries)==len(set(libraries)),'invalid replay')
    def data(group,key,expected):
        a=np.fromfile(WORK/'inputs'/f'{group}-{key}.bin',np.uint8)
        need(a.size==expected,'truncated '+key)
        return a
    weights=data('early','weights',10657152)
    need(np.array_equal(weights,data('late','weights',weights.size)),'weights changed')
    stages=[(first,num,data(key,'constants',num*1472),data(key,'in',size),data(key,'out',size))
            for key,first,num in [('early',2,147),('late',154,35)]]
    functions=[]
    for lib in libraries:
        invoke=bridge(lib)
        area=np.frombuffer(mmap.mmap(-1,(size+65535)&~65535),np.uint8)
        invoke(0)
        functions.append((invoke,area))
    times=[[] for _ in functions]
    try:
        for i in range(n+4):
            order=list(range(len(functions)))
            if i%2:order.reverse()
            for idx in order:
                invoke,area=functions[idx]
                values=[]
                for first,num,constants,src,expected in stages:
                    area[:size]=src
                    a=invoke(1,frame=i,firstPass=first,weights=weights.ctypes.data,
                             constants=constants.ctypes.data,src=area.ctypes.data,dst=area.ctypes.data,
                             size=(28<<20) if first==2 else size)
                    need(a.dispatched==num and a.gpu>0,'wrong number of passes')
                    if i==0 or i==n+3:
                        if not np.array_equal(area[:size],expected):
                            bad=np.nonzero(area[:size]!=expected)[0]
                            raise ValueError(f'path {idx}, stage {first}: {len(bad)} changed bytes, first at {bad[0]}')
                    values.append(a.gpu)
                if i>=4:times[idx].append([*values,sum(values)])
    finally:
        for invoke,_ in functions:invoke(2)
    for i,group in enumerate(times):
        print('REPLAY',i,n,[round(statistics.median(col),4) for col in zip(*group)],flush=True)
    return times


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--samples',type=int,default=5)
    cli.add_argument('--libs',type=Path,nargs='+')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    if args.name=='build':build()
    elif args.name=='replay':
        times=replay(args.libs,args.samples)
        (WORK/'replay.json').write_text(json.dumps(times)+'\n')
    else:capture(args.name,args.dry_run)
