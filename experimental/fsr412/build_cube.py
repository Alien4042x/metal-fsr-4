"""Build the experimental ABI v1 dylib with optional game telemetry."""
from pathlib import Path
import argparse
import json
import os
import subprocess
import tempfile

from lite import BASE, digest, inspect_spv, load, modules, need
from matrix import generate, STAGES

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
RCAS='b67ca7b829aa6cb95fbafd05f2b8d0209e370db448edc7c99fc9bd668147f23c'
MSL='aa5bd0b4faeb157701e5d4937cd3f5a4e1ecdfa5f232d0493c97b7e6707f6cc3'


def opaque(src):
    need(digest(src)==MSL and src.count(b'rw_rcas_output.write(')==4 and
         src.count(b').xyzz, uint2(')==4,'unverified RCAS output')
    return src.replace(b'rw_rcas_output.write(',b'rw_rcas_output.write(float4(').replace(
        b').xyzz, uint2(',b'), 1.0f), uint2(')


def build_loader(work,stamps=False,sdk240=None):
    loader=work/'amd_fidelityfx_loader_dx12.dll'
    cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    cfg=json.loads((ROOT/'.local/fg401/inputs.json').read_text())
    subprocess.run([cxx,'-std=c++17','-O2','-Wall','-Wextra','-Werror','-shared',
                    *(['-DWF_FSR_SDK_240','-I',sdk240] if sdk240 else []),
                    '-DFSR4_PROVIDER_INLINE_HELPER=1','-DWF_FSR412_LITE=1','-static',
                    *(['-DWF_FSR412_TRANSFER_STAMPS'] if stamps else []),
                    '-static-libstdc++','-static-libgcc','-I','src/runtime','-I','src/bridge',
                    'src/runtime/fsr4_ffx_provider.cpp','src/bridge/context_native_dll.cpp',
                    'src/runtime/fsr4_full_metal_dll.cpp','-o',loader,'-ld3d12','-ldxgi','-ldxguid'],
                   cwd=ROOT,check=True)
    subprocess.run([Path(cfg['runtime'])/'bin/winebuild','--builtin',loader],check=True)
    data=loader.read_bytes()
    need(b'4.1.2 Lite WineForge experimental' in data and b'4.0.2 WineForge experimental' not in data
         and b'FSR provider/native model mismatch' in data,'wrong loader version')
    return loader


def build(out,kcd=False,stamps=False,sdk240=None):
    out=out.resolve()
    if stamps:
        need(kcd and out not in ((BASE/'kcd').resolve(),(BASE/'cube').resolve()),
             'transfer stamps require --kcd and a private --out')
    if kcd:
        need(out.resolve()!=(BASE/'cube').resolve(),'preserve measured Cube library')
    vk,_,meta=load(BASE)
    key=meta['extra']['rcas_222']
    rcas=modules(vk,{key})[key]
    info=inspect_spv(rcas)
    need(info['sha256']==RCAS and info['local']==[64,1,1] and info['entry']=='fsr_rcas_pass',
         'expected explicit exposure RCAS')
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='build-lite-') as tmp:
        work=Path(tmp)
        p=work/'rcas.spv'
        p.write_bytes(rcas)
        src=opaque(subprocess.check_output([BASE/'spirv-cross',p,'--msl','--msl-version','31000']))
        # Reconstruct the verified graph from the pinned input for this build.
        generate(BASE/'direct',work/'matrix',STAGES)
        for path in (work/'matrix').iterdir():
            need(path.read_bytes()==(BASE/'matrix'/path.name).read_bytes(),'matrix drift '+path.name)
        graph=digest((work/'matrix/graph.json').read_bytes())
        binary=work/'native.dylib'
        subprocess.run(['xcrun','clang++','-std=c++17','-arch','arm64','-O3','-fobjc-arc',
            '-fvisibility=hidden','-dynamiclib','-Wall','-Wextra','-Werror','-DWF_FSR412_CUBE',
            *(['-DWF_FSR412_KCD'] if kcd else []),
            *(['-DWF_FSR412_TRANSFER_STAMPS'] if stamps else []),
            f'-DCUBE_GRAPH_SHA="{graph}"',f'-DCUBE_RCAS_SHA="{digest(src)}"',
            ROOT/'src/runtime/fsr4_full_metal_register_final.mm','-framework','Foundation',
            '-framework','Metal','-o',binary],check=True)
        out.mkdir(exist_ok=True)
        if kcd:
            need((BASE/'cube/rcas.metal').read_bytes()==src,'RCAS drift')
            loader=build_loader(work,stamps,sdk240)
            loader.replace(out/loader.name)
        else:
            (out/'rcas.metal').write_bytes(src)
        binary.replace(out/'native.dylib')
        print(json.dumps(dict(graph=graph,rcas=digest(src),binary=digest((out/'native.dylib').read_bytes()))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--kcd',action='store_true')
    parser.add_argument('--transfer-stamps',action='store_true',help='instrument the Cube bridge for --gpu-timeline')
    args=parser.parse_args()
    build(args.out or BASE/('kcd' if args.kcd else 'cube'),args.kcd,args.transfer_stamps)
