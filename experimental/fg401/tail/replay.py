"""Replay legacy v1 captures with their original native library. See replay_stages.py for v2."""
import argparse
import ctypes as c
import json
from pathlib import Path
import numpy as np
import run
import probe
from probe import need
from prepare import check_sources

TRANSFER=64<<20
PINS={'b1':'55165485f72a385ed4b34b0a0da8c1c3744b0f6bfa5cda2833d04e1e02974df1',
      't0':'e356c70ad53bca39b27751154ddd71546e0a7c4c84003232ec43b9799bc4c748'}

class Args(c.Structure):
    _fields_=[(name,c.c_uint32) for name in ('version','length','op','frame')]+[
        (name,c.c_uint64) for name in ('weights','constants','src','dst','size')]+[
        ('gpuMs',c.c_double),('completed',c.c_uint32),('dispatched',c.c_uint32)]

def prepare(capture,paths,records,results):
    need(all(r.get('tail_version',1)==1 for r in records),'use replay_stages.py for v2')
    need(c.sizeof(Args)==72 and c.sizeof(c.c_void_p)==8,'unsupported ABI')
    need([r['tail'] for r in records]==['control','metal'] and all(r['pixels'] for r in records)
         and results[1]['tail_bytes']==TRANSFER,'expected wide A/B captures')
    check_sources(probe.OUT/'tail')
    need(records[1]['tail_sha256']==probe.tail_hashes(),'different Metal build')
    rec=json.loads((capture/'run.json').read_text())
    need(rec.get('capture176') is True and rec['cube']==0,'expected successful PSO 176 capture')
    for key in ('provider','driver','shader_build','native_sha256','scene_sha256','width','height'):
        need(rec[key]==records[0][key]==records[1][key],'different '+key)
    hashes=probe.check_capture176(capture)['sha256']
    need(all(hashes[k]==v for k,v in PINS.items()),'unrecognized weights or tensor sizes')
    inputs=[np.memmap(p/'u0-before.bin',dtype=np.uint8,mode='r',shape=run.SCRATCH) for p in paths]
    expected=np.memmap(paths[0]/'u0-after.bin',dtype=np.uint8,mode='r',shape=run.SCRATCH)
    need(results[0]['scratch_sha256']['u0-after']==results[1]['scratch_sha256']['u0-after'],
         'different live outputs')
    for src in inputs:
        need(np.array_equal(src[TRANSFER:],expected[TRANSFER:]),'changes beyond transfer window')
    return inputs,expected

def compare_output(src,out,expected):
    need(src.size==expected.size==run.SCRATCH and out.size==TRANSFER,'incorrect replay size')
    return int(np.count_nonzero(out!=expected[:TRANSFER])+np.count_nonzero(src[TRANSFER:]!=expected[TRANSFER:]))

def replay(capture,paths,records,results):
    inputs,expected=prepare(capture,paths,records,results)
    weights=np.fromfile(capture/'t0.bin',dtype=np.uint8)
    # The replay uses the pinned wide tensor sizes. Live calls bind each SDK cbuffer separately.
    constants=np.tile(np.fromfile(capture/'b1.bin',dtype=np.uint8),33)
    need(weights.nbytes==10657152 and constants.nbytes==33*1472,'wrong binding length')
    lib=c.CDLL(str(probe.OUT/'tail/tail.dylib'))
    entry=c.c_void_p.in_dll(lib,'__wine_unix_call_funcs').value
    need(entry,'missing Metal entry point')
    invoke=c.CFUNCTYPE(c.c_int32,c.c_void_p)(entry)
    def call(op,**kwargs):
        args=Args(version=1,length=c.sizeof(Args),op=op,**kwargs)
        need(invoke(c.byref(args))==0 and args.completed==1,'Metal replay failed')
        return args
    proof=dict(capture176=capture.name,bindings_sha256=PINS,
               dylib_sha256=records[1]['tail_sha256']['tail.dylib'],
               input_sha256=[r['scratch_sha256']['u0-before'] for r in results],
               expected_sha256=results[0]['scratch_sha256']['u0-after'],
               input_delta_bytes=int(np.count_nonzero(inputs[0]!=inputs[1])),
               compared_bytes=run.SCRATCH,dispatches=[],output_mismatch_bytes=[])
    call(0)
    try:
        for i,src in enumerate(inputs):
            out=np.full(TRANSFER,0xa5,np.uint8)
            a=call(1,frame=i,weights=weights.ctypes.data if i==0 else 0,
                   constants=constants.ctypes.data,src=src.ctypes.data,dst=out.ctypes.data,size=TRANSFER)
            need(a.dispatched==33 and a.gpuMs>0,'incomplete graph')
            proof['dispatches'].append(a.dispatched)
            proof['output_mismatch_bytes'].append(compare_output(src,out,expected))
    finally:
        call(2)
    need(probe.tail_hashes()==records[1]['tail_sha256'],'replay files changed')
    need(proof['output_mismatch_bytes']==[0,0],f'Metal output differs from AMD {proof}')
    return proof

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture176',type=Path)
    parser.add_argument('--compare',nargs=6,type=Path,required=True,metavar=('CAP_A','CAP_B','A1','B1','B2','A2'))
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.run:
        result=run.compare(args.compare,replay=lambda *a: replay(args.capture176,*a))
        text=json.dumps(result,indent=2)
        if args.output:
            with args.output.open('x') as out:out.write(text+'\n')
        print(text)
    else:
        need(not args.output,'output requires --run')
        records,results,_=zip(*(run.validate(p) for p in args.compare[:2]))
        prepare(args.capture176,args.compare[:2],records,results)
        print('Inputs verified, no GPU execution or timing comparison')
