"""Cross-check MLFG entries in both SDKs before reusing a Metal dispatch layout."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

sys.dont_write_bytecode=True
from versions import OUT, FG, app, inputs
sys.path.insert(0,str(app.probe.HERE))
from extract_dxil import dxbc_at
from translate import lower_set

need = app.need
LLVM = os.environ.get('LLVM_DIS', '/opt/homebrew/opt/llvm@15/bin/llvm-dis')


def containers(path):
    data=path.read_bytes()
    shaders={}
    for m in re.finditer(b'DXBC',data):
        blob=dxbc_at(data,m.start())
        if not blob:
            continue
        key=hashlib.sha256(blob).hexdigest()
        if key in shaders:
            need(shaders[key][1]==blob,'ambiguous DXBC '+key)
            continue
        chunks={}
        for i in struct.unpack_from('<%dI'%struct.unpack_from('<I',blob,28)[0],blob,32):
            chunks[blob[i:i+4]]=blob[i+8:i+8+struct.unpack_from('<I',blob,i+4)[0]]
        if b'DXIL' in chunks:
            shaders[key]=(chunks,blob)
    return shaders


def ir(chunks):
    raw=chunks[b'DXIL']
    need(raw[24:28]==b'BC\xc0\xde','unexpected DXIL program')
    return subprocess.run([LLVM,'-o','-','-'],input=raw[24:],capture_output=True,check=True).stdout


def compare():
    inputs()
    old=containers(app.probe.checked(app.FG,app.probe.SPECS['provider_sha256']))
    new=containers(OUT/FG)
    table=re.findall(r'\{\d+, "([a-f0-9]+)",',(app.probe.HERE/'fg_shader_cache_manifest.hpp').read_text())
    need(len(table)==194 and set(table)<=old.keys(),'wrong reference set')
    mat={item['id'] for item in app.probe.SPECS['shaders']}
    need(len(mat)==78 and max(mat)<191,'wrong matrix set')
    def check(i):
        prior=old[table[i]][0]
        # PSV includes the entry point, thread group and resource bindings.
        hits=[k for k,(s,_) in new.items() if s.get(b'PSV0')==prior[b'PSV0']]
        need(len(hits)==1, f'no unique match for ML pass {i}')
        key=hits[0]
        curr,blob=new[key]
        for field in (b'SFI0',b'ISG1',b'OSG1'):
            need(prior[field]==curr[field],f'changed shader requirements {i}')
        a,b=ir(prior),ir(curr)
        entry=f'define void @mlfi_4k_pass{i}()'.encode()
        need(entry in a and entry in b,f'wrong ML entry {i}')
        def normalized(s):
            return re.sub(rb'!"dxcoob [^"]+"',b'!"dxcoob"',s)
        return dict(id=i,sha256=key,bytes=len(blob),matrix=i in mat,
                    same_ir_except_compiler=normalized(a)==normalized(b))
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(check,range(191)))
    need(len({r['sha256'] for r in rows})==191,'duplicate pass')
    return rows, new


def run(build=False,sample=None):
    if build and sample is None:
        need(not (OUT/'fg401-shaders').exists(),'translated cache already exists')
    rows, new=compare()
    changed=[x['id'] for x in rows if not x['same_ir_except_compiler']]
    print('ML passes',len(rows),'changed IR',len(changed),changed,flush=True)
    (OUT/'passes.json').write_text(json.dumps(rows,indent=2)+'\n')
    if not build:
        return
    selected=[dict(r,lowered_file=r['sha256']+'.bin') for r in rows
              if r['matrix'] and (sample is None or sample==r['id'])]
    need(len(selected)==(78 if sample is None else 1),'bad shader selection')
    cfg=json.loads((app.probe.OUT/'inputs.json').read_text())
    with tempfile.TemporaryDirectory(dir=OUT,prefix='lower-') as tmp:
        tmp=Path(tmp)
        src=tmp/'originals'
        src.mkdir()
        for row in selected:
            (src/('shader-%03d.dxbc'%row['id'])).write_bytes(new[row['sha256']][1])
        lower_set(cfg,tmp,selected,selected,False,None,app.sha(OUT/FG),reference=False)
        if sample is None:
            dest=OUT/'fg401-shaders'
            need(not dest.exists(),'separate the previous build before replacing it')
            (tmp/'fg401-shaders').rename(dest)
            (tmp/'build.json').replace(OUT/'build.json')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--build',action='store_true')
    cli.add_argument('--sample',type=int)
    args=cli.parse_args()
    run(args.build or args.sample is not None,args.sample)
