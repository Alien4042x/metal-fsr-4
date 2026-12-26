"""Validate the full reference capture and benchmark the two native shader implementations."""
import argparse
import json
from pathlib import Path
import re
import statistics
import struct
import subprocess
import sys
import tempfile

from generate import LAYOUTS, DXIL, IR, OUT, need, sha
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from probe import check_capture176
from verify import verify


def verify_inputs(kernels,capture):
    meta=json.loads((kernels/'kernels.json').read_text())
    need((meta['shader'],meta['ir'],meta['dxil'])==(176,IR,DXIL),'unexpected reference')
    need((meta['reference'],meta['resident'])==LAYOUTS.get(meta.get('layout','original')),
         'unknown Metal variant')
    expected_skips = 0 if meta.get('layout') == 'loops' else 34
    need(meta['skipped_round_trips']==expected_skips,'wrong staging count')
    for key in ('reference','resident'):
        need(sha((kernels/(key+'.metal')).read_bytes())==meta[key],'wrong Metal file')
    run=json.loads((capture/'run.json').read_text())
    need(run.get('capture176') and run['pixels'] and run['mode']=='fg' and run['width']==3440
         and run['height']==1440 and run['frames']==8 and run['shader_build'].startswith('reference-'),
         'need a full reference capture at 3440 x 1440')
    evidence=verify(capture)
    data=check_capture176(capture)
    evidence['capture176']=data
    need(evidence==json.loads((capture/'verified.json').read_text()),'capture metadata mismatch')
    need(data['scratch_bytes']==232915648 and
         struct.unpack_from('<II',(capture/'b1.bin').read_bytes(),84*16)==(430,180),'unexpected shape')
    return meta,data


def analyze(text):
    lines=text.splitlines()
    need('FAIL' not in text and lines[-1:] == ['PASS pass=176 comparisons=56 timed=48'],'incomplete replay')
    for key in ('reference','resident'):
        need(lines.count(f'COMPILED {key} width=32 shared=3072')==1,'wrong compute pipeline')
    checks=[line for line in lines if line.startswith('CHECK ')]
    need(checks==[f'CHECK {tag} different_amd=0 different_native=0' for tag in 'AB'],'output mismatch')
    device=re.findall(r'^DEVICE (.+)$',text,re.M)
    info=re.findall(r'^INPUT scratch=232915648 weights=10657152 constants=1472 changed=(\d+)$',text,re.M)
    need(len(device)==len(info)==1 and 0<int(info[0])<=232915648,'missing or empty input')
    data=[line for line in lines if line.startswith('SAMPLE')]
    need(len(data)==56,'missing or duplicate sample')
    values={'A':[],'B':[]}
    for i,line in enumerate(data):
        tag='ABBABAAB'[i%8]
        match=re.fullmatch(rf'SAMPLE {i} {tag} warm={int(i<8)} gpu_ms=(\d+\.\d+)',line)
        need(match and 0<float(match[1])<10000,'invalid order or GPU time')
        if i>=8:values[tag].append(float(match[1]))
    def stats(x):
        return dict(n=len(x),median=statistics.median(x),mean=statistics.mean(x),p95=sorted(x)[22],
                    min=min(x),max=max(x))
    a,b=map(stats,values.values())
    blocks=[statistics.median(values['A'][i:i+4])-statistics.median(values['B'][i:i+4])
            for i in range(0,24,4)]
    return dict(device=device[0],grid=[14,90,1],changed_bytes=int(info[0]),verified_dispatches=56,
                different_bytes=0,reference_ms=a,resident_ms=b,block_savings_ms=blocks,
                median_reduction_percent=(1-b['median']/a['median'])*100)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('--kernels',type=Path,default=OUT)
    parser.add_argument('--run',action='store_true')
    args=parser.parse_args()
    meta,data=verify_inputs(args.kernels,args.capture)
    print('Pass 176 inputs and reference verified',flush=True)
    if not args.run:return
    dest=Path(tempfile.mkdtemp(prefix='replay-',dir=args.kernels))
    print(dest,flush=True)
    exe=OUT/'replay'
    with (dest/'replay.log').open('wb') as log:
        proc=subprocess.run([exe,args.kernels,args.capture],stdout=log,stderr=subprocess.STDOUT,timeout=120)
    text=(dest/'replay.log').read_text()
    need(proc.returncode==0,text[-700:])
    result=analyze(text)
    if meta.get('layout') == 'loops':
        result['loops_ms'] = result.pop('resident_ms')
    result.update(capture=args.capture.name,inputs=data,kernels=meta,executable_sha256=sha(exe.read_bytes()))
    (dest/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('inputs','kernels')},indent=2))


if __name__=='__main__':
    main()
