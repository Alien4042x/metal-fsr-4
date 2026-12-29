"""Verify the actual Cube transport ABI, RCAS, resets and opaque alpha outside Wine."""
import ctypes as c
import json
import math
import os
from pathlib import Path
import sys
import numpy as np

from lite import BASE, need
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'fg401/game/perf'))
from temporal_check import Frame, Params, MODES, W, H, plane, digest


def check(modes,library=BASE/'cube/native.dylib',*,assets=BASE):
    if assets is None:
        os.environ.pop('METAL_FSR4_ASSET_ROOT',None)
    else:
        os.environ['METAL_FSR4_ASSET_ROOT']=str(assets)
    os.environ.pop('METAL_FSR4_NEURAL_HEIGHT',None)
    need(c.sizeof(Frame)==496 and Frame.inputs.offset==136,'unexpected ABI')
    lib=c.CDLL(str(library))
    invoke=(c.CFUNCTYPE(c.c_int32,c.POINTER(Frame))*1).in_dll(lib,'__wine_unix_call_funcs')[0]
    checks={}
    for mode in modes:
        w,h=MODES[mode]
        f=Frame(version=1,size=c.sizeof(Frame),max_width=W,max_height=H)
        def call(op):
            f.op,f.completed,f.validated,f.gpu_ms=op,0,0,math.nan
            rc=invoke(c.byref(f))
            need(not rc and f.completed and not f.pending,f'{mode} op {op} error {f.error!r}')
        color=plane(w,h,4,np.float16)
        z=plane(w,h,1,np.uint32)
        mv=plane(w,h,2,np.float16)
        exp=plane(1,1,1,np.float16)
        output=plane(W,H,4,np.float16)
        inputs=color,z,mv,exp
        f.inputs[:]=[a.ctypes.data for a in inputs]
        f.sizes[:]=[len(a.base) for a in inputs]
        f.output=output.ctypes.data
        f.output_size=len(output.base)
        x=np.arange(w)[None,:]
        y=np.arange(h)[:,None]
        exp.fill(1)
        color[...,0]=(x+.5)/w
        color[...,1]=(y+.5)/h
        color[...,3]=1
        outputs=[]
        call(0)
        try:
            for i,shift in enumerate((0,3,6,0,0)):
                moving=(x-shift>w//4)&(x-shift<w*3//4)&(y>h//4)&(y<h*3//4)
                color[...,2]=np.where(moving,((x-shift)//4+y//4)&1,.3)
                z[...,0]=np.where(moving,0xef900000,0x0f100000)
                mv[...,0]=np.where(moving,-3/w,0)
                mv[...,1]=0
                f.frame=i
                f.params=Params(width=W,height=H,rw=w,rh=h,mvx=1,mvy=1,inverted=1,
                                reset=i in (0,3,4),sharpen=1,padding=2**(-.6) if i!=4 else .25,
                                exposure=1,output_pitch=output.strides[0])
                f.params.pitch[:]=[a.strides[0] for a in inputs]
                f.params.format[:]=(10,44,34,54)
                output.fill(np.nan)
                call(1)
                need(f.validated and math.isfinite(f.gpu_ms) and f.gpu_ms>0,'unverified GPU result')
                outputs.append(digest(output))
                need(abs(float(output[...,0].mean(dtype=np.float64))-.5)<.015,'unexpected linear HDR ramp')
            need(outputs[0]==outputs[3] and outputs[0]!=outputs[4] and len(set(outputs[:3]))==3,
                 'reset, motion or RCAS check failed')
            checks[mode]=outputs
        finally:
            call(2)
    return checks


if __name__=='__main__':
    print(json.dumps(check(sys.argv[1:] or MODES)))
