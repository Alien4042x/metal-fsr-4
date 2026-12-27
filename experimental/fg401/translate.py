"""Rebuild the FG 4.0.1 AGS matrix shader set from local SDK + DXC inputs."""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path
from probe import OUT, HERE, SDK, FG, SPECS, checked, win, need, changed_shader

TOOLS=HERE/'ags_lowering'
DXC={'dxcompiler.dll':'570a1a7357893615417edf5ab356625b5b6b721a131bc7331bf17289d4928ed7',
     'dxil.dll':'9cccc7ef419da73fa314fdaecae831c6c20206ae70732c9093f95193378ced10'}

def normalized(path):
    blob=bytearray(path.read_bytes())
    need(blob[:4]==b'DXBC' and len(blob)>=36 and len(blob)==int.from_bytes(blob[24:28],'little'),'invalid shader container')
    # Historical reference hashes use the DXBC header without the optional
    # container checksum. DXC validates the assembled shader before this step.
    blob[4:20]=bytes(16)
    return bytes(blob)

def build(config,sample,paired,tree=False,vector=False):
    cfg=json.loads(config.read_text())
    provider=checked(SDK/FG,SPECS['provider_sha256'])
    need(sum((paired,tree,vector))<=1,'conflicting variants')
    subset='tree' if tree else 'vector' if vector else None
    selected=[r for r in SPECS['shaders'] if sample is None or sample==r['id']]
    rows=[r for r in selected if not subset or changed_shader(subset,r['id'])]
    need(len(rows)==(1 if sample is not None else 18 if tree else 26 if vector else 78),'bad shader selection')
    dest=Path(tempfile.mkdtemp(dir=OUT,prefix=subset+'-' if subset else 'paired-' if paired else 'reference-'))
    print(dest,flush=True)
    src=dest/'originals'
    subprocess.run([sys.executable,HERE/'extract_dxil.py',provider,'--output-dir',src],check=True)
    lower_set(cfg,dest,rows,selected,paired,subset,SPECS['provider_sha256'],reference=True)


def lower_set(cfg,dest,rows,selected,paired,subset,provider_hash,*,reference):
    # The caller verifies the provider, pass identities and input hashes.
    tree,vector=subset=='tree',subset=='vector'
    scene=Path(cfg['scene']).resolve()
    engine=Path(cfg['runtime']).resolve()/'bin'
    cxx=Path(os.environ.get('MINGW_CXX',Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    for f,h in DXC.items():checked(scene/f,h)
    src=dest/'originals'
    scratch=dest/'work'
    scratch.mkdir()
    for f in DXC:shutil.copy2(scene/f,scratch/f)
    for row in rows:
        ident='%03d'%row['id']
        checked(src/f'shader-{ident}.dxbc',row['sha256']).rename(scratch/f'fg-shader-{ident}.bin')
    for tool in ('disassemble_ir','assemble_ir'):
        subprocess.run([cxx,'-std=c++17','-O2','-static',TOOLS/(tool+'.cpp'),'-o',scratch/(tool+'.exe'),'-ld3dcompiler'],check=True)
    env={k:os.environ[k] for k in ('HOME','USER','LOGNAME','LANG','TMPDIR','PATH') if k in os.environ}
    env.update(WINE_X64_TRANSLATOR='apple',CROSSARCH_RUNTIME_DIR=cfg['d3dmetal'],
               WINEUSYNC='1',WINEPREFIX=str(dest/'prefix'),WINEDEBUG='-all',
               WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=',
               WMMA_LOOP_MATMUL='1',WMMA_OPTIMIZE_IR='1',WMMA_PAIR_K='1' if paired else '0',
               WMMA_TREE_SELECT='1' if tree else '0',WMMA_VECTOR_LOAD='1' if vector else '0')
    def execute(args):
        # Wine can keep inherited pipes open after the tool has already exited.
        with (dest/'build.log').open('a+b') as log:
            start=log.tell()
            result=subprocess.run(args,cwd=scratch,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=90)
            log.seek(start)
            report=log.read().decode(errors='replace')
        need(result.returncode==0,f'error {result.returncode} {report[-480:]}')
        return report
    cache=dest/'fg401-shaders'
    cache.mkdir()
    if subset:
        for r in selected:
            if changed_shader(subset,r['id']):continue
            name=r['lowered_file']
            shutil.copy2(checked(Path(cfg['shaders'])/name,r['lowered_sha256']),cache/name)
    try:
        execute([engine/'wine','wineboot.exe','-i'])
        report=execute([engine/'wine',win(scratch/'disassemble_ir.exe'),win(scratch)])
        need(f'DISASSEMBLED count={len(rows)} failed=0' in report,'disassembly')
        for idx,row in enumerate(rows,1):
            ident='%03d'%row['id']
            text=scratch/f'fg-shader-{ident}.bin.ll'
            ir=scratch/'lowered.ll'
            execute([sys.executable,TOOLS/'lower_ags.py',text,ir])
            report=execute([engine/'wine',win(scratch/'assemble_ir.exe'),win(scratch/'dxcompiler.dll'),
                            win(ir),win(scratch/'model.bin'),win(scratch/'check.ll')])
            need('VALIDATE_STATUS=00000000' in report and 'REDISASSEMBLE hr=00000000' in report,'DXIL validation')
            blob=normalized(scratch/'model.bin')
            actual=hashlib.sha256(blob).hexdigest()
            if reference and not paired and not subset:need(actual==row['lowered_sha256'],f'reference mismatch {ident}: {actual}')
            if subset:need(actual!=row['lowered_sha256'],f'unchanged candidate shader {ident}')
            (cache/row['lowered_file']).write_bytes(blob)
            if idx%10==0 or idx==len(rows):print('validated',idx,'of',len(rows),flush=True)
        record={'provider':provider_hash,'paired':paired,'tree':tree,'vector':vector,
                'hashes':{r['sha256']:hashlib.sha256((cache/r['lowered_file']).read_bytes()).hexdigest() for r in selected}}
        (dest/'build.json').write_text(json.dumps(record,indent=2)+'\n')
    finally:
        if (dest/'prefix').is_dir():
            for opt in ('-k','-w'):
                subprocess.run([engine/'wineserver',opt],env=env,timeout=20,check=opt=='-w')
            if not (dest/'prefix').is_symlink():shutil.rmtree(dest/'prefix')
if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--config',type=Path,default=OUT/'inputs.json')
    a.add_argument('--sample',type=int)
    a.add_argument('--paired',action='store_true',help='test two consecutive K steps per iteration')
    a.add_argument('--tree',action='store_true',help='balanced B selection in the 18 final matrix shaders')
    a.add_argument('--vector',action='store_true',help='vector reads in 26 matrix shaders')
    args=a.parse_args()
    build(args.config,args.sample,args.paired,args.tree,args.vector)
