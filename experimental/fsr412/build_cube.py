"""Build the experimental ABI v1 dylib with optional game telemetry."""
from pathlib import Path
import argparse
import json
import os
import plistlib
import re
import subprocess
import tempfile

from lite import BASE, digest, inspect_spv, load, need
from matrix import generate, STAGES
from sdk240 import RCAS_OFFSET, shader

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
RCAS='b67ca7b829aa6cb95fbafd05f2b8d0209e370db448edc7c99fc9bd668147f23c'
MSL='aa5bd0b4faeb157701e5d4937cd3f5a4e1ecdfa5f232d0493c97b7e6707f6cc3'


def opaque(src):
    need(digest(src)==MSL and src.count(b'rw_rcas_output.write(')==4 and
         src.count(b').xyzz, uint2(')==4,'unverified RCAS output')
    # A 16x16 RCAS tile can cross the last row or column (e.g. 1080p).
    # Guard each of its four writes independently, preserving the SDK filter.
    def guard(match):
        position=match[2]
        return (b'if (all(uint2('+position+b') < uint2(rw_rcas_output.get_width(), rw_rcas_output.get_height()))) ' + match[1])
    src,count=re.subn(rb'(rw_rcas_output.write\(.*?, uint2\((_\d+)\)\);)',guard,src)
    need(count==4,'unrecognised RCAS tile')
    return src.replace(b'rw_rcas_output.write(',b'rw_rcas_output.write(float4(').replace(
        b').xyzz, uint2(',b'), 1.0f), uint2(')


def build_loader(work,stamps=False,sdk240=None,*,packed_input=False,winebuild=None):
    loader=work/'amd_fidelityfx_loader_dx12.dll'
    cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    if winebuild is None:
        cfg=json.loads((ROOT/'.local/fg401/inputs.json').read_text())
        winebuild=Path(cfg['runtime'])/'bin/winebuild'
    subprocess.run([cxx,'-std=c++17','-O2','-Wall','-Wextra','-Werror','-shared',
                    *(['-DWF_FSR_SDK_240','-I',sdk240] if sdk240 else []),
                    *(['-DWF_FSR412_PACKED_INPUT'] if packed_input else []),
                    '-DFSR4_PROVIDER_INLINE_HELPER=1','-DWF_FSR412_LITE=1','-static',
                    *(['-DWF_FSR412_TRANSFER_STAMPS'] if stamps else []),
                    '-static-libstdc++','-static-libgcc','-I','src/runtime','-I','src/bridge',
                    'src/runtime/fsr4_ffx_provider.cpp','src/bridge/context_native_dll.cpp',
                    'src/runtime/fsr4_full_metal_dll.cpp','-o',loader,'-ld3d12','-ldxgi','-ldxguid','-lbcrypt'],
                   cwd=ROOT,check=True)
    subprocess.run([winebuild,'--builtin',loader],check=True)
    data=loader.read_bytes()
    need(b'4.1.2 Lite WineForge experimental' in data and b'4.0.2 WineForge experimental' not in data
         and b'FSR provider/native model mismatch' in data,'wrong loader version')
    return loader


def build_fg_forwarder(work, winebuild):
    forwarder=work/'amd_fidelityfx_framegeneration_dx12.dll'
    cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
    if winebuild is None:
        cfg=json.loads((ROOT/'.local/fg401/inputs.json').read_text())
        winebuild=Path(cfg['runtime'])/'bin/winebuild'
    subprocess.run([cxx,'-std=c++17','-O2','-Wall','-Wextra','-Werror','-shared',
                    '-static','-static-libstdc++','-static-libgcc','src/runtime/fsr_fg_forwarder.cpp',
                    '-o',forwarder,'-ld3d12','-ldxgi','-ldxguid','-lbcrypt'],cwd=ROOT,check=True)
    subprocess.run([winebuild,'--builtin',forwarder],check=True)
    return forwarder


def embedded_assets(matrix, graph, rcas):
    manifest=(matrix/'graph.json').read_bytes()
    need(digest(manifest)==graph,'embedded graph mismatch')
    parsed=json.loads(manifest)
    programs={key+'.metal':meta['msl_sha256'] for key,meta in parsed['modules'].items()
              if 'msl_sha256' in meta}
    need(len(programs)==14 and all(Path(name).name==name for name in programs),
         'expected the 14 Lite shader files')
    weights={mode+'.bin':parsed['networks']['lite'][mode]['initializer_sha256']
             for mode in ('standard','ultra')}
    files={'matrix/graph.json':manifest,'cube/rcas.metal':rcas}
    for name,expected in {**programs,**weights}.items():
        blob=(matrix/name).read_bytes()
        need(digest(blob)==expected,'embedded asset mismatch '+name)
        files['matrix/'+name]=blob
    return plistlib.dumps(files,fmt=plistlib.FMT_BINARY)


def compile_native(binary, graph, src, *, kcd, stamps=False, inline_depth=False, packed_input=False,
                   embed_matrix=None, motion_probe=False):
    need(not inline_depth or kcd,'inline depth requires the game-shaped Cube fixture')
    need(not (inline_depth and packed_input),'packed-input fixture has its own depth format')
    need(not motion_probe or (kcd and packed_input),'motion probe needs the private packed-input fixture')
    command=['xcrun','clang++','-std=c++17','-arch','arm64','-O3','-fobjc-arc',
        '-fvisibility=hidden','-dynamiclib','-Wall','-Wextra','-Werror','-DWF_FSR412_CUBE',
        *(['-DWF_FSR412_KCD'] if kcd else []),
        *(['-DWF_FSR412_TRANSFER_STAMPS'] if stamps else []),
        *(['-DWF_FSR412_INLINE_DEPTH'] if inline_depth else []),
        *(['-DWF_FSR412_PACKED_INPUT'] if packed_input else []),
        *(['-DWF_FSR412_MOTION_PROBE'] if motion_probe else []),
        f'-DCUBE_GRAPH_SHA="{graph}"',f'-DCUBE_RCAS_SHA="{digest(src)}"',
        ROOT/'src/runtime/fsr4_full_metal_register_final.mm','-framework','Foundation',
        '-framework','Metal','-o',binary]
    if embed_matrix is None:
        subprocess.run(command,check=True)
    else:
        with tempfile.TemporaryDirectory(dir=binary.parent,prefix='embed-lite-') as name:
            payload=Path(name)/'fsr-assets.plist'
            payload.write_bytes(embedded_assets(embed_matrix,graph,src))
            subprocess.run([*command,'-DWF_FSR412_EMBEDDED_ASSETS',
                            '-install_name','@rpath/metal-fsr4.dylib',
                            '-Xlinker','-sectcreate','-Xlinker','__DATA_CONST',
                            '-Xlinker','__fsr_assets','-Xlinker',payload],check=True)


def build(out,kcd=False,stamps=False,sdk240=None,*,packed_input=False,assets=BASE,
          embed_assets=False,winograd=False,winebuild=None,motion_probe=False):
    out=out.resolve()
    need(not motion_probe or (kcd and packed_input),'--motion-probe requires --kcd --packed-input')
    if packed_input:
        need(winograd,"the packed game adapter requires --winograd for variable extents")
        need(kcd and out not in ((BASE/'kcd').resolve(),(BASE/'cube').resolve()),
             'packed inputs require --kcd and a private --out')
    if stamps:
        need(kcd and out not in ((BASE/'kcd').resolve(),(BASE/'cube').resolve()),
             'transfer stamps require --kcd and a private --out')
    if kcd:
        need(out.resolve()!=(BASE/'cube').resolve(),'preserve measured Cube library')
    vk,_=load(assets)
    rcas=shader(vk,RCAS_OFFSET)
    info=inspect_spv(rcas)
    need(info['sha256']==RCAS and info['local']==[64,1,1] and info['entry']=='fsr_rcas_pass',
         'expected explicit exposure RCAS')
    with tempfile.TemporaryDirectory(dir=out.parent,prefix='build-lite-') as tmp:
        work=Path(tmp)
        p=work/'rcas.spv'
        p.write_bytes(rcas)
        src=opaque(subprocess.check_output([assets/'spirv-cross',p,'--msl','--msl-version','31000']))
        # Reconstruct the verified graph from the pinned input for this build.
        generate(assets/'direct',work/'matrix',STAGES,winograd=winograd)
        for path in (work/'matrix').iterdir():
            need(path.read_bytes()==(assets/'matrix'/path.name).read_bytes(),'matrix drift '+path.name)
        graph=digest((work/'matrix/graph.json').read_bytes())
        binary=work/'native.dylib'
        compile_native(binary, graph, src, kcd=kcd, stamps=stamps, packed_input=packed_input,
                       embed_matrix=work/'matrix' if embed_assets else None,motion_probe=motion_probe)
        out.mkdir(exist_ok=True)
        if kcd:
            need((assets/'cube/rcas.metal').read_bytes()==src,'RCAS drift')
            loader=build_loader(work,stamps,sdk240,packed_input=packed_input,winebuild=winebuild)
            forwarder=build_fg_forwarder(work,winebuild)
            loader.replace(out/loader.name)
            forwarder.replace(out/forwarder.name)
        else:
            (out/'rcas.metal').write_bytes(src)
        binary.replace(out/'native.dylib')
        print(json.dumps(dict(graph=graph,rcas=digest(src),binary=digest((out/'native.dylib').read_bytes()))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--assets',type=Path,default=BASE,help='directory containing the SDK DLLs and generated graphs')
    parser.add_argument('--kcd',action='store_true')
    parser.add_argument('--transfer-stamps',action='store_true',help='instrument the Cube bridge for --gpu-timeline')
    parser.add_argument('--sdk240',type=Path,help='root of the FSR SDK 2.4.0 headers')
    parser.add_argument('--packed-input',action='store_true',help='build a private game probe supporting packed HDR and D32S8')
    parser.add_argument('--motion-probe',action='store_true',help='sample depth and motion above screen center in the packed-input fixture')
    parser.add_argument('--embed-assets',action='store_true',help='embed the verified Metal assets in native.dylib')
    parser.add_argument('--winograd',action='store_true',help='build from the optimized Winograd matrix graph')
    parser.add_argument('--winebuild',type=Path,help='path to the target Wine runtime’s winebuild executable')
    args=parser.parse_args()
    build(args.out or BASE/('kcd' if args.kcd else 'cube'),args.kcd,args.transfer_stamps,args.sdk240,
          packed_input=args.packed_input, assets=args.assets, embed_assets=args.embed_assets,
          winograd=args.winograd, winebuild=args.winebuild, motion_probe=args.motion_probe)
