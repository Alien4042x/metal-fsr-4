"""One interval around AMD FG401 steps 173 to 181. Validate every scratch output."""
import argparse
import json
from pathlib import Path
import re
import statistics
import struct
import subprocess
import sys
import tempfile

from prepare import PSOS, ROOT, SPECS_BY_ID, digest, verify as verify_programs
from probe import check_capture168_176, need, checked, HERE, OUT
from verify import verify
sys.path.insert(0, str(HERE / 'native176'))
from dx12 import run as run_wine


def inputs(capture):
    programs = verify_programs()
    record = json.loads((capture/'run.json').read_text())
    need(record.get('capture168_176') and record['mode']=='fg' and record['pixels'] and
         record['shader_build'].startswith('reference-') and record['frames']==8 and
         (record['width'],record['height'])==(3440,1440), 'need a wide reference range capture')
    checked(capture/'fixture/fg401.exe',record['cube_sha256'])
    for i, row in SPECS_BY_ID.items():
        if i in PSOS:
            checked(capture/'fixture/fg401-shaders'/row['lowered_file'],programs[i]['dxil'])
    data = check_capture168_176(capture)
    evidence = verify(capture)
    evidence['capture168_176'] = data
    need(evidence == json.loads((capture/'verified.json').read_text()), 'inconsistent capture')
    for i in PSOS:
        b = (capture/f'b1-{i}.bin').read_bytes()
        for slot in range(79,85):
            shape = (215,90) if slot < 84 else (430,180)
            need(struct.unpack_from('<II',b,16*slot)==shape, 'unexpected tensor size')
    return dict(capture=capture.name, inputs=data, programs=programs, cube_sha256=record['cube_sha256'])


def stats(values):
    need(len(values)==24 and all(0 < v < 10000 for v in values),'invalid series')
    return dict(n=len(values),median=statistics.median(values),mean=statistics.mean(values),
                min=min(values),max=max(values),p95=sorted(values)[22])


def savings(a,b):
    return dict(ms=a-b,percent=(1-b/a)*100)


def metal(text):
    rows = [s for s in text.splitlines() if s.startswith('RANGE ')]
    need(len(rows)==78 and rows[-1]=='RANGE PASS first=168 last=176 verified=56 timed=48',
         'missing or duplicated Metal records')
    need(re.fullmatch(r'RANGE DEVICE \S.*',rows[0]), 'missing device')
    expected=[f'RANGE PSO {tag} {pso} width=32' for tag in 'AB' for pso in PSOS]
    expected.extend(f'RANGE CHECK {tag} pre176=0' for tag in 'AB')
    need(rows[1:21]==expected,'pipeline or prefix mismatch')
    gpu,wall={'A':[],'B':[]},{'A':[],'B':[]}
    for i, s in enumerate(rows[21:-1]):
        tag = 'ABBABAAB'[i%8]
        match=re.fullmatch(rf'RANGE SAMPLE {i} {tag} warm={int(i<8)} gpu_ms=(\d+\.\d+) wall_ms=(\d+\.\d+) different=0',s)
        need(match,'sample order or Metal mismatch')
        g,w=map(float,match.groups())
        need(0 < g <= w+0.1 and 0 < w < 10000,'invalid Metal interval')
        if i>=8:
            gpu[tag].append(g)
            wall[tag].append(w)
    blocks = [statistics.median(gpu['A'][i:i+4])-statistics.median(gpu['B'][i:i+4]) for i in range(0,24,4)]
    result=dict(device=rows[0][13:],complete_runs=56,prefix_checks=2,different_bytes=0,block_savings_ms=blocks)
    for k,label in zip('AB',('base','loops')):
        result[label]=dict(gpu_ms=stats(gpu[k]),submit_to_completion_ms=stats(wall[k]))
    result['loop_savings']=savings(result['base']['gpu_ms']['median'],result['loops']['gpu_ms']['median'])
    return result


def dx(text):
    rows=[s for s in text.splitlines() if s.startswith('DXRANGE ')]
    need(len(rows)==36 and rows[-1]=='DXRANGE PASS verified=32 timed=24', 'incomplete D3D run')
    need(re.fullmatch(r'DXRANGE DEVICE \S.*', rows[0]) and rows[2]=='DXRANGE CHECK pre176=0','adapter or prefix')
    ready=re.fullmatch(r'DXRANGE READY hz=([1-9]\d*) first=168 last=176 bytes=232915648',rows[1])
    need(ready,'invalid D3D clock or range')
    hz=int(ready[1])
    prev=0
    gpu,wall,upload,readback=[],[],[],[]
    for i,s in enumerate(rows[3:-1]):
        match=re.fullmatch(rf'DXRANGE SAMPLE i={i} start=(\d+) end=(\d+) wall_ms=(\d+\.\d+) different=0 upload_ms=(\d+\.\d+) readback_ms=(\d+\.\d+)',s)
        need(match,'sample order or D3D mismatch')
        a,b=int(match[1]),int(match[2])
        g=(b-a)*1000/hz
        w,u,r=map(float,match.groups()[2:])
        need(prev<a<b and g<=w+0.1 and all(0<x<10000 for x in (w,u,r)), 'invalid D3D interval')
        prev=b
        if i>=8:
            gpu.append(g)
            wall.append(w)
            upload.append(u)
            readback.append(r)
    marker=any('[D3DMetal:' in line and 'ID3D12GraphicsCommandListMPL::SetMarker' in line for line in text.splitlines())
    return dict(adapter=rows[0][15:],hz=hz,d3dmetal_marker=marker,complete_runs=32,prefix_checks=1,different_bytes=0,
                gpu_ms=stats(gpu),submit_to_completion_ms=stats(wall),upload_ms=stats(upload),
                readback_ms=stats(readback),copy_pair_ms=stats([a+b for a,b in zip(upload,readback)]))


def check_prefix(capture, metadata):
    # This transfer experiment is specific to one input and its captured layout.
    sums=metadata['inputs']['sha256']
    need(sums['u0-before']=='dbe8c5f4194ac577b10a85750c27564fa2534170b952d717b18ddc5e8720f829',
         'unverified input for the 16 MiB transfer')
    need(all(sums[f'b1-{i}']=='55165485f72a385ed4b34b0a0da8c1c3744b0f6bfa5cda2833d04e1e02974df1'
             for i in PSOS), 'unknown constants')
    for key in ('pre176','after'):
        with (capture/'u0-before.bin').open('rb') as a, (capture/f'u0-{key}.bin').open('rb') as b:
            a.seek(16 << 20)
            b.seek(16 << 20)
            while chunk:=a.read(4 << 20):
                need(chunk==b.read(len(chunk)),'changed bytes outside transfer window')
            need(not b.read(1),'unequal scratch lengths')


def hybrid(text):
    rows=[s for s in text.splitlines() if s.startswith('HYBRID ')]
    need(len(rows)==61 and rows[-1]=='HYBRID PASS verified=56 timed=48', 'incomplete hybrid run')
    need(re.fullmatch(r'HYBRID DEVICE \S.*',rows[0]) and
         re.fullmatch(r'HYBRID READY hz=[1-9]\d* first=168 last=176 bytes=232915648',rows[1]) and
         rows[3]=='HYBRID CHECK dx12_pre176=0 metal_pre176=0', 'hybrid setup or prefix mismatch')
    ready=re.fullmatch(r'HYBRID METAL device=(\S.*) pipelines=9 transfer=16777216',rows[2])
    need(ready and any('[D3DMetal:' in s and 'ID3D12GraphicsCommandListMPL::SetMarker' in s
                       for s in text.splitlines()), 'missing Metal device or D3DMetal signal')
    wall={'A':[],'B':[]}
    gpu,overhead=[],[]
    for i,s in enumerate(rows[4:-1]):
        k='ABBABAAB'[i%8]
        m=re.fullmatch(rf'HYBRID SAMPLE {i} {k} warm={int(i<8)} wall_ms=(\d+\.\d+) metal_ms=(\d+\.\d+) different=0',s)
        need(m,'hybrid sequence or output mismatch')
        w,g=map(float,m.groups())
        need(0<w<10000 and (g==0 if k=='A' else 0<g<=w),'invalid bridge or control time')
        if i>=8:
            wall[k].append(w)
            if k=='B':
                gpu.append(g)
                overhead.append(w-g)
    a,b=map(stats,wall.values())
    blocks=[statistics.median(wall['A'][i:i+4])-statistics.median(wall['B'][i:i+4]) for i in range(0,24,4)]
    return dict(adapter=rows[0][14:],device=ready[1],complete_runs=56,prefix_checks=2,different_bytes=0,
                transfer_bytes_each_way=16777216,dx12_wall_ms=a,hybrid_wall_ms=b,metal_gpu_ms=stats(gpu),
                other_wall_ms=stats(overhead),block_savings_ms=blocks,net_savings=savings(a['median'],b['median']))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture',type=Path)
    parser.add_argument('--run',choices=('metal','dx12','hybrid'))
    args=parser.parse_args()
    capture=args.capture.resolve(strict=True)
    metadata=inputs(capture)
    print('Verified capture and both sets of 9 programs',flush=True)
    if args.run=='hybrid':
        check_prefix(capture,metadata)
        metadata['bridge_sha256']=digest((ROOT/'bridge.dylib').read_bytes())
    if not args.run:
        return
    dest=Path(tempfile.mkdtemp(dir=ROOT,prefix=args.run+'-'))
    print(dest,flush=True)
    log=dest/(args.run+'.log')
    if args.run=='metal':
        exe=ROOT/'replay'
        with log.open('wb') as stream:
            subprocess.run([exe,ROOT,capture],stdout=stream,stderr=subprocess.STDOUT,check=True,timeout=240)
        result=metal(log.read_text())
    else:
        exe=ROOT/(args.run+'.exe')
        config=json.loads((OUT/'inputs.json').read_text())
        wine=Path(config['runtime'])/'bin'
        run_wine(wine/'wine',wine/'wineserver',Path(config['d3dmetal']).resolve(strict=True),
                 exe,ROOT/'dxil',capture,dest)
        log=dest/'dx12.log'
        analyze=hybrid if args.run=='hybrid' else dx
        result=analyze(log.read_text(errors='replace'))
    print(json.dumps(result,indent=2))
    metadata.update(backend=args.run,executable_sha256=digest(exe.read_bytes()),log_sha256=digest(log.read_bytes()))
    (dest/'result.json').write_text(json.dumps(dict(metadata=metadata,result=result),indent=2)+'\n')


if __name__=='__main__':
    main()
