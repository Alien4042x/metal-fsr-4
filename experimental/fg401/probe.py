"""Run a strict AMD ML FG 4.0.1 test in its own Wine prefix, without a game."""
import argparse, hashlib, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=ROOT/'.local/fg401'
# Historical input for shader comparison only. The submodule now ships FG 4.0.2.
SDK=OUT/'sdk'
FG='amd_fidelityfx_framegeneration_dx12.dll'
LOADER='amd_fidelityfx_loader_dx12.dll'
SPECS=json.loads((HERE/'shader_manifest.json').read_text())
DRIVER='4e7dc37aebea3a90e3d3cc43e24cb2b54176b2535315f20dbe63b3b7cfc56b1e'

def need(ok,msg):
    if not ok: raise ValueError(msg)

def checked(path,sha):
    need(hashlib.sha256(path.read_bytes()).hexdigest()==sha,f'wrong input {path}')
    return path

def win(path):
    return 'Z:'+str(path).replace('/','\\')

def changed_shader(kind,number):
    if kind=='tree':return number>=154
    if kind=='vector':return number>=154 or 92<=number<=106
    raise ValueError('unknown shader subset')

def variant_cube(dest,kind):
    dest=dest.resolve(strict=True)
    need(dest.parent==OUT and kind in ('paired','tree','vector') and dest.name.startswith(kind+'-'),'expected a local variant build')
    record=json.loads((dest/'build.json').read_text())
    need(record['provider']==SPECS['provider_sha256'] and record[kind] is True,'wrong shader set')
    targets=record['hashes']
    need(set(targets)=={s['sha256'] for s in SPECS['shaders']},'incomplete variant manifest')
    header=(HERE/'fg_shader_cache_manifest.hpp').read_text()
    for row in SPECS['shaders']:
        sha=targets[row['sha256']]
        need(re.fullmatch('[a-f0-9]{64}',sha),'invalid digest')
        if kind!='paired':
            need((sha!=row['lowered_sha256'])==changed_shader(kind,row['id']),'unexpected shader subset')
        checked(dest/'fg401-shaders'/row['lowered_file'],sha)
        old='"'+row['sha256']+'", "'+row['lowered_sha256']+'"'
        need(header.count(old)==1,'source manifest mismatch')
        header=header.replace(old,'"'+row['sha256']+'", "'+sha+'"')
    (dest/'variant_manifest.hpp').write_text(header)
    cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    subprocess.run([cxx,'-std=c++17','-Wall','-Wextra','-Werror','-O2','-static','-municode',
                    '-DWF_CUBE_AMD401','-DWF_FG401_VARIANT','-I'+str(dest),
                    '-Isrc/runtime','experimental/cube/scene.cpp','-o',dest/'fg401.exe',
                    '-ld3d12','-ldxgi','-ldxguid','-ld3dcompiler','-lpsapi','-lbcrypt'],cwd=ROOT,check=True)
    return targets

def inputs(config,paired=None,tree=None,vector=None):
    variants={k:v for k,v in [('tree',tree),('vector',vector),('paired',paired)] if v}
    need(len(variants)<=1,'choose a single translation')
    kind,variant=next(iter(variants.items()),(None,None))
    cfg={k:Path(v).resolve(strict=True) for k,v in json.loads(config.read_text()).items()}
    fx=cfg['scene']
    files={FG:checked(SDK/FG,SPECS['provider_sha256']),
           'amdxcffx64.dll':checked(cfg['driver'],DRIVER),
           'amdxc64.dll':OUT/'amdxc64.dll','fg401.exe':OUT/'fg401.exe'}
    files['scene_ffx_gamepath.hlsl']=HERE/'scene_ffx_gamepath.hlsl'
    for n in (LOADER,'amd_fidelityfx_upscaler_dx12.dll','dxcompiler.dll','dxil.dll'):
        files[n]=fx/n
    need(len(SPECS['shaders'])==78,'incomplete manifest')
    targets=variant_cube(variant,kind) if variant else {}
    if variant:
        cfg['shaders']=variant.resolve()/'fg401-shaders'
        files['fg401.exe']=variant.resolve()/'fg401.exe'
    for s in SPECS['shaders']:
        name=s['lowered_file']
        need(name==s['sha256']+'.bin','invalid shader name')
        files['fg401-shaders/'+name]=checked(cfg['shaders']/name,targets.get(s['sha256'],s['lowered_sha256']))
    need(len(files)==87 and all(p.is_file() for p in files.values()),'fixture incomplete')
    for f in ('bin/wine','bin/wineserver'):
        need((cfg['runtime']/f).is_file(),f)
    return cfg,files

def capture_hashes(path,sizes):
    digests={}
    for name,length in sizes:
        file=path/(name+'.bin')
        need(file.stat().st_size==length,'wrong capture size '+name)
        with file.open('rb') as f:
            digest=hashlib.sha256()
            nonzero=False
            for chunk in iter(lambda:f.read(1024*1024),b''):
                digest.update(chunk)
                nonzero=nonzero or any(chunk)
        need(nonzero,'empty capture '+name)
        digests[name]=digest.hexdigest()
    return digests

def check_capture176(path):
    lines=[line for line in (path/'cube.log').read_text(errors='replace').splitlines() if line.startswith('FG401_CAPTURE')]
    match=re.fullmatch(r'FG401_CAPTURE frame=4 step=181 pso=176 grid=14,90,1 executed=196 u0=([1-9][0-9]*) t0=10657152 b1=1472',
                       lines[0]) if len(lines)==1 else None
    need(match,'missing or invalid PSO 176 dispatch')
    scratch=int(match[1])
    need(scratch==232915648,'unexpected wide scratch size')
    digests=capture_hashes(path,[('b1',1472),('t0',10657152),('u0-before',scratch),('u0-after',scratch)])
    need(digests['u0-before']!=digests['u0-after'],'PSO 176 scratch unchanged')
    return dict(frame=4,step=181,pso=176,grid=[14,90,1],scratch_bytes=scratch,sha256=digests)

def check_capture168_176(path):
    lines=[line for line in (path/'cube.log').read_text(errors='replace').splitlines()
           if line.startswith(('FG401_CAPTURE','FG401_BINDING_ERROR'))]
    need(len(lines)==9,'missing or duplicate PSO 168-176 dispatch')
    steps=[]
    for pso,line in enumerate(lines,168):
        grid=[112,1,1] if pso%2 else [14,90,1]
        prefix=f"FG401_CAPTURE frame=4 step={pso+5} pso={pso} grid={','.join(map(str,grid))}"
        t0=0 if pso%2 else 10657152
        need(line==prefix+f' executed=196 u0=232915648 t0={t0} b1=1472 same_views=1',f'invalid PSO {pso} capture')
        steps.append(dict(step=pso+5,pso=pso,grid=grid,t0_bound=bool(t0)))
    sizes=[(f'b1-{pso}',1472) for pso in range(168,177)]+[('t0',10657152)]
    sizes.extend((name,232915648) for name in ('u0-before','u0-pre176','u0-after'))
    digests=capture_hashes(path,sizes)
    need(len({digests[name] for name in ('u0-before','u0-pre176','u0-after')})==3,'unchanged PSO range scratch')
    return dict(frame=4,steps=steps,scratch_bytes=232915648,sha256=digests)

TAIL_INPUTS=['tail.dylib']+[f'loops/{i}.metal' for i in range(156,189)]

MIDDLE_MATRIX=(108,110,115,117,119,*range(121,143,3),145,147)
STEM_MATRIX=(*range(2,17,2),20,22,24,*range(26,48,3),50,52)
PREFETCH=(*range(28,50,3),*range(123,145,3))
COMPACT=(2,4,6,10,12,14,57,59,86,88,*range(92,107,2),119,*range(121,143,3),
         *range(158,165,2),*range(168,175,2),*range(178,185,2))
FAST=(156,166,176,186,188)
SHARED=('shared','fast')
STEM=('stem',)+SHARED
TILED=('tiles',)+STEM
FULL_EARLY=('middle',)+TILED
FRONT=('front','matrix')+FULL_EARLY
TAIL_MODES=('control','metal','wide','direct','dual','fused','both')+FRONT
DOUBLE=('dual','fused','both')+FRONT
MAPPED=('direct','dual','fused')+FRONT

def tail_files(kind):
    need(kind in TAIL_MODES,'invalid strategy')
    if kind=='control':return []
    names=list(TAIL_INPUTS)
    if kind!='metal':
        names+=['resident/154.metal' if kind=='fused' else 'loops/154.metal','loops/155.metal']
    if kind in STEM:names+=[f'../stem/loops/{i}.metal' for i in range(2,57)]
    if kind in FRONT:names+=[f'../front/loops/{i}.metal' for i in range(57,91)]
    if kind in DOUBLE:names+=[f'../early/loops/{i}.metal' for i in range(91,107)]
    if kind in FULL_EARLY:names+=[f'../middle/loops/{i}.metal' for i in range(107,149)]
    if kind=='matrix' or kind in FULL_EARLY:
        ids={*range(57,82,2),*range(86,107,2),*range(154,189,2)}
        if kind in STEM:ids.update(STEM_MATRIX)
        if kind in FULL_EARLY:ids.update(MIDDLE_MATRIX)
        names=[f'matrix/{Path(name).name}' if name.endswith('.metal') and int(Path(name).stem) in ids
               else name for name in names]
    if kind in TILED:
        names=[f'tiles/{Path(name).name}' if name.startswith('matrix/') and int(Path(name).stem)>=154
               else name for name in names]
    if kind in STEM:
        names=[f'compact/{Path(name).name}' if name.endswith('.metal') and int(Path(name).stem) in COMPACT
               else name for name in names]
    if kind=='fast':
        names=[f'fast/{Path(name).name}' if name.startswith('tiles/') and int(Path(name).stem) in FAST
               else name for name in names]
    return names

def tail_hashes(kind='metal'):
    hashes={}
    for name in tail_files(kind):
        data=(OUT/'tail'/name).read_bytes()
        need(data,'empty tail input '+name)
        hashes[name]=hashlib.sha256(data).hexdigest()
    return hashes

def run(cfg,files,w,h,n,pixels,mode='fg',capture176=False,capture168_176=False,*,tail=None,front_cost=False):
    need(not front_cost or (mode=="gpu-prefixes" and w==3440 and h==1440),"front profile needs wide prefixes")
    if tail is not None:
        need(tail in TAIL_MODES and (w,h)==(3440,1440) and not (capture176 or capture168_176)
             and ((pixels and mode=='fg' and n==8) or (not pixels and mode=='gpu-timing' and 20<=n<=160)),
             'invalid tail mode')
        need(files['fg401.exe']==OUT/'fg401.exe' and cfg['shaders'].parent.name.startswith('reference-'),
             'tail requires reference build')
        metal_inputs=tail_hashes(tail)
    need(not (capture176 and capture168_176),'conflicting capture modes')
    need(not (capture176 or capture168_176) or (w,h,n,pixels,mode)==(3440,1440,8,True,'fg'),'capture requires wide pixel test')
    need(mode in ('fg','fsr-only','gpu-timing','gpu-prefixes') and (mode=='fg' or not pixels),'timing mode')
    need(mode!='gpu-prefixes' or n==101,'prefix profile requires 101 inputs')
    out=Path(tempfile.mkdtemp(dir=OUT,prefix=f'cube-{w}-'))
    print(out,flush=True)
    fx=out/'fixture'
    (fx/'fg401-shaders').mkdir(parents=True)
    for name,p in files.items():shutil.copy2(p,fx/name)
    for arch in ('x86_64','aarch64'):
        target=out/'package/lib/wine'/(arch+'-windows')
        target.mkdir(parents=True)
        shutil.copy2(cfg['loader'],target/LOADER)
    wine=cfg['runtime']/'bin/wine'
    server=cfg['runtime']/'bin/wineserver'
    env={k:os.environ[k] for k in ('HOME','USER','LOGNAME','LANG','TMPDIR','PATH') if k in os.environ}
    env.update(WINEPREFIX=str(out/'prefix'),WINE_X64_TRANSLATOR='apple',WINEUSYNC='1',
        GRAPHICS_BACKEND='d3dmetal',D3DMETAL_RUNTIME_DIR=str(cfg['d3dmetal']),
        CROSSARCH_RUNTIME_DIR=str(cfg['d3dmetal']),
        WINEDEBUG='-all,err+all',WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=;amdxc64,amdxcffx64,amd_fidelityfx_framegeneration_dx12=n',
        METAL_FSR4_ASSET_ROOT=str(cfg['assets']),METAL_FSR4_NEURAL_HEIGHT='720',METAL_FSR4_UPGRADE31='1',
        METAL_FG401_ADAPTER=win(fx/'amdxc64.dll'),METAL_FSR4_FG='4.0.1',MLFG_UPGRADE='1',
        WF_CUBE_WIDTH=str(w),WF_CUBE_HEIGHT=str(h),WF_CUBE_RENDER_WIDTH=str((w*10+8)//17),
        WF_CUBE_RENDER_HEIGHT=str((h*10+8)//17),WF_CUBE_PROVIDER='fsr4',WF_CUBE_SECONDS='60',
        WF_CUBE_FRAMES=str(n),FSR_LAB_OUTPUT_DIR=win(out),MTL_HUD_ENABLED='0')
    if pixels:env['WF_FG401_PIXELS']='1'
    if capture176:env['WF_FG401_CAPTURE176']='1'
    if capture168_176:env['WF_FG401_CAPTURE168_176']='1'
    if tail is not None:
        env['WF_FG401_TAIL']=tail
        if tail!='control':env['WF_FG401_TAIL_LIB']='\\??\\'+win(OUT/'tail/tail.dylib')
    if mode=='fsr-only':
        for key in ('METAL_FG401_ADAPTER','METAL_FSR4_FG','MLFG_UPGRADE'):del env[key]
        env['WF_FG401_FSR_ONLY']='1'
    if mode in ('gpu-timing','gpu-prefixes'):env['WF_FG401_GPU_TIMING']='1'
    if front_cost:env['WF_FG401_FRONT_COST']='1'
    if mode=='gpu-prefixes':env['WF_FG401_PREFIXES']='1'
    cmd=[sys.executable,ROOT/'tools/fsr4-env.py','--prefix-cache','--game',fx,'--package',out/'package',
         '--library',cfg['native'],'--',wine,fx/'fg401.exe']
    record=dict(mode=mode,width=w,height=h,frames=n,pixels=pixels,driver=DRIVER,provider=SPECS['provider_sha256'],
                native_sha256=hashlib.sha256(cfg['native'].read_bytes()).hexdigest(),
                shader_build=cfg['shaders'].parent.name,
                scene_sha256=hashlib.sha256(files['scene_ffx_gamepath.hlsl'].read_bytes()).hexdigest(),
                cube_sha256=hashlib.sha256(files['fg401.exe'].read_bytes()).hexdigest())
    if tail is not None:
        record.update(tail=tail,tail_version=5,tail_sha256=metal_inputs,started_ns=time.time_ns(),
                      adapter_sha256=hashlib.sha256((fx/'amdxc64.dll').read_bytes()).hexdigest(),
                      loader_sha256=hashlib.sha256(cfg['loader'].read_bytes()).hexdigest())
    if front_cost:record['front_cost']=True
    if capture176:record['capture176']=True
    if capture168_176:record['capture168_176']=True
    try:
        for name,command in [('boot',[wine,'wineboot.exe','-i']),('cube',cmd)]:
            with (out/(name+'.log')).open('wb') as f:
                p=subprocess.run(command,cwd=fx,env=env,stdin=subprocess.DEVNULL,stdout=f,
                                 stderr=subprocess.STDOUT,timeout=300 if tail else 100)
            record[name]=p.returncode
            need(p.returncode==0,f'{name} returned {p.returncode}, see {out}/{name}.log')
    finally:
        if (out/'prefix').is_dir():
            for opt in ('-k','-w'):
                record[opt]=subprocess.run([server,opt],env=env,timeout=20).returncode
        (out/'run.json').write_text(json.dumps(record,indent=2)+'\n')
        if record.get('-w')==0 and not (out/'prefix').is_symlink():
            shutil.rmtree(out/'prefix')
    if tail:need(metal_inputs==tail_hashes(tail),'tail files changed during run')
    return out

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('--config',type=Path,default=OUT/'inputs.json')
    a.add_argument('--run',action='store_true')
    a.add_argument('--wide',action='store_true')
    captures=a.add_mutually_exclusive_group()
    captures.add_argument('--capture168-176',action='store_true',help='capture PSO 168 through 176 on frame 4 of a wide pixel run')
    captures.add_argument('--capture176',action='store_true',help='capture PSO 176 raw buffers on frame 4 of a wide pixel run')
    candidates=a.add_mutually_exclusive_group()
    candidates.add_argument('--paired',type=Path,help='directory created by translate.py --paired')
    candidates.add_argument('--tree',type=Path,help='directory created by translate.py --tree')
    candidates.add_argument('--vector',type=Path,help='directory created by translate.py --vector')
    a.add_argument('--timing',type=int,default=0)
    modes=a.add_mutually_exclusive_group()
    modes.add_argument('--fsr-only',dest='mode',action='store_const',const='fsr-only',
                       help='direct Present without initializing FG, requires --timing')
    modes.add_argument('--gpu-timing',dest='mode',action='store_const',const='gpu-timing',
                       help='GPU timestamps around AMD generation only, requires --timing')
    modes.add_argument('--gpu-prefixes',dest='mode',action='store_const',const='gpu-prefixes',
                       help='cost only, no valid output images or FPS, requires --timing 101')
    a.add_argument("--front-cost",action="store_true",help="profile passes 2 through 90 with --wide --gpu-prefixes")
    a.set_defaults(mode='fg')
    args=a.parse_args()
    need(not (args.capture176 or args.capture168_176) or (args.wide and not args.timing),'capture requires --wide and no timing')
    need(args.timing==0 or 20<=args.timing<=160,'timing count')
    need(args.mode=='fg' or args.timing,'--timing required')
    need(args.mode!='gpu-prefixes' or args.timing==101,'prefix profile requires 101 inputs')
    need(not args.front_cost or args.wide and args.mode=="gpu-prefixes","use --wide --gpu-prefixes")
    cfg,files=inputs(args.config,args.paired,args.tree,args.vector)
    print('FG401_INPUTS verified=78 provider='+SPECS['provider_sha256'],flush=True)
    if args.run:
        w,h=(3440,1440) if args.wide else (1280,720)
        path=run(cfg,files,w,h,args.timing or 8,not args.timing,args.mode,args.capture176,args.capture168_176,front_cost=args.front_cost)
        from verify import verify
        result=verify(path)
        if args.capture176:result['capture176']=check_capture176(path)
        if args.capture168_176:result['capture168_176']=check_capture168_176(path)
        summary=json.dumps(result,indent=2)
        (path/'verified.json').write_text(summary+'\n')
        print(summary)
