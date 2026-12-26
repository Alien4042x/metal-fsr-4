"""Re-run the instrumented Metal kernels on AMD's exact frame-4 inputs."""
import argparse
import ctypes as c
import json
import mmap
from pathlib import Path
import numpy as np
from benchmark import compare, read, scratch
from replay import Args, PINS
from prepare import check_sources
import probe
import run
from probe import need

class StageArgs(Args):
    _fields_=[('mode',c.c_uint32),('firstPass',c.c_uint32),('copyInMs',c.c_double),('copyOutMs',c.c_double)]

def inputs(control,candidate,sizes):
    need(c.sizeof(StageArgs)==96 and c.sizeof(c.c_void_p)==8,'unsupported ABI')
    comparison=compare([control,candidate],[])
    rec,result,_=read(candidate)
    kind=rec['tail']
    need(kind in ('wide','direct')+probe.DOUBLE,'requires native PSO 154')
    check_sources(probe.OUT/'tail',kind)
    need(rec['tail_sha256']==probe.tail_hashes(kind),'different Metal programs')
    need(set(result['constants_sha256'].values())=={PINS['b1']} and
         result['scratch_sha256']['t0']==PINS['t0'],'unexpected tensor sizes or weights')
    first,window=(57,24) if kind in probe.FRONT else (91,16)
    need(rec['tail_version']<3 or kind in probe.FRONT or kind not in probe.DOUBLE,
         'v3 early snapshot precedes PSO 57, cannot replay from PSO 91')
    stop=149 if rec['tail_version']>=4 else 107
    if stop==149 and kind in probe.DOUBLE:
        need(kind in probe.FULL_EARLY,'v4 snapshot ends after PSO 148, use middle or tiles')
        window=28
    if rec['tail_version']>=5 and kind in probe.DOUBLE:
        need(kind in probe.STEM,'v5 early snapshot starts at PSO 2, use stem, shared or fast')
        first=2
    nconst=max(35,stop-first)
    constants=np.tile(np.fromfile(probe.checked(sizes,PINS['b1']),np.uint8),nconst)
    weights=np.fromfile(control/'t0.bin',np.uint8)
    need(constants.nbytes==nconst*1472 and weights.nbytes==10657152,'wrong binding length')
    stages=([(first,stop-first,'early',window<<20)] if kind in probe.DOUBLE else [])+[(154,35,'u0',64<<20)]
    for p in (control,candidate):
        for _,_,name,n in stages:
            need(np.array_equal(scratch(p,name+'-before')[n:],scratch(p,name+'-after')[n:]),
                 'output exceeds transfer window')
    return rec,comparison,stages,weights,constants

def execute(control,candidate,data):
    rec,report,stages,weights,constants=data
    mode=probe.TAIL_MODES.index(rec['tail'])
    lib=c.CDLL(str(probe.OUT/'tail/tail.dylib'))
    entry=c.c_void_p.in_dll(lib,'__wine_unix_call_funcs').value
    need(entry,'missing Metal entry point')
    invoke=c.CFUNCTYPE(c.c_int32,c.c_void_p)(entry)
    def call(op,**kwargs):
        a=StageArgs(version=2,length=c.sizeof(StageArgs),op=op,mode=mode,**kwargs)
        need(invoke(c.byref(a))==0 and a.completed==1,'Metal replay failed')
        return a
    # Match the lifetime, alignment and aliasing of the live Metal views.
    shared=rec['tail'] in probe.SHARED
    dst=np.frombuffer(mmap.mmap(-1,(run.SCRATCH+65535)&~65535),dtype=np.uint8)
    src=dst if shared else np.frombuffer(mmap.mmap(-1,64<<20),dtype=np.uint8)
    proof=[]
    call(0)
    try:
        for i,p in enumerate((control,candidate)):
            for first,count,name,n in stages:
                before=scratch(p,name+'-before')
                after=scratch(p,name+'-after')
                dst.fill(0xa5)
                window=run.SCRATCH if shared else n
                src[:window]=before[:window]
                a=call(1,frame=i,firstPass=first,weights=weights.ctypes.data,
                       constants=constants.ctypes.data,src=src.ctypes.data,dst=dst.ctypes.data,size=n)
                need(a.dispatched==count and a.gpuMs>0,'wrong replay execution')
                mismatch=int(np.count_nonzero(dst[:window]!=after[:window])+
                             np.count_nonzero(before[window:]!=after[window:]))
                need(not shared or np.all(dst[window:]==0xa5),'write beyond shared scratch')
                need(mismatch==0,f'{p.name} {name} has {mismatch} incorrect bytes')
                proof.append(dict(source=p.name,first=first,dispatches=count,
                                  compared_bytes=run.SCRATCH,output_mismatch_bytes=mismatch))
    finally:
        call(2)
    need(probe.tail_hashes(rec['tail'])==rec['tail_sha256'],'replay input changed')
    return dict(report,bindings=PINS,replays=proof)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('control',type=Path)
    parser.add_argument('candidate',type=Path)
    parser.add_argument('sizes',type=Path,help='b1.bin with the pinned tensor dimensions')
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    need(not args.output or args.run and not args.output.exists(),'use a fresh output file with --run')
    data=inputs(args.control,args.candidate,args.sizes)
    if args.run:
        result=execute(args.control,args.candidate,data)
        report=json.dumps(result,indent=2)
        if args.output:
            with args.output.open('x') as out:out.write(report+'\n')
        print(report)
    else:
        print('Validated live inputs. No GPU dispatch.')
