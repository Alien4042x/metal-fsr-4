"""Enumerate AMD DX12 providers on the Cube device, never use a game prefix."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
OUT = PROJECT / '.local/fg402'
sys.path.insert(0, str(PROJECT/'experimental/fg401/game/fixture'))
import launch as app

VENDOR = PROJECT/'src/vendor'
PIN = json.loads((VENDOR/'fsr-sdk-2.4.0-lock.json').read_text())
SDK = PIN['commit']
BASE = 'https://raw.githubusercontent.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/' + SDK + '/Kits/FidelityFX/'
UP = 'amd_fidelityfx_upscaler_dx12.dll'
FG = app.probe.FG
LOCK = PIN['files']


def inputs(fetch=False):
    for name, sha in LOCK.items():
        dest = OUT/'sdk'/name
        if name == 'signedbin/'+FG:
            dest = OUT/FG
        elif name == 'signedbin/'+UP:
            dest = PROJECT/'.local/fsr412'/UP
        if fetch and not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            local = VENDOR/'fsr-sdk'/name
            data = local.read_bytes() if local.is_file() else subprocess.check_output(
                ['curl','-fsSL','--max-time','90',BASE+name])
            app.need(hashlib.sha256(data).hexdigest()==sha, 'wrong download '+name)
            with dest.open('xb') as f:
                f.write(data)
        app.probe.checked(dest,sha)


def parse(text):
    app.need(text.splitlines().count('ENUM_DONE')==1, 'missing or duplicated completion')
    result = {}
    for kind in ('FG','SWAP','UPSCALE'):
        count = re.findall(r'^PROVIDERS '+kind+r' count=(\d+)$',text,re.M)
        rows = re.findall(r'^VERSION '+kind+r' id=([0-9a-f]{16}) name=(.+)$',text,re.M)
        app.need(len(count)==1 and len(rows)==int(count[0])==len(dict(rows)), 'invalid '+kind+' list')
        result[kind] = dict(rows)
    return result


def probe(dry=False):
    inputs()
    cfg=app.inputs()
    engine=cfg['runtime']/'bin'
    with tempfile.TemporaryDirectory(dir=OUT,prefix='enumerate-') as scratch:
        tmp=Path(scratch)
        cxx=os.environ.get('MINGW_CXX',str(Path.home()/'llvm-mingw/bin/x86_64-w64-mingw32-clang++'))
        exe=tmp/'versions.exe'
        subprocess.run([cxx,'-std=c++17','-municode','-Werror','-Wall','-Wextra','-O2','-static',
                        '-I',OUT/'sdk',HERE/'versions.cpp','-o',exe,'-ld3d12','-ldxgi','-ldxguid'],check=True)
        adapter=tmp/'amdxc64.dll'
        app.build_adapter(adapter,cfg['driver'])
        prefix=tmp/'prefix'
        env=app.environment(tmp,cfg,prefix,exe.name)
        env={k:v for k,v in env.items() if not k.startswith(('WINE_DXGI_','METAL_','WF_FG','MTL_HUD_'))}
        env.update(WINEDEBUG='-all',WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=;amdxc64,amdxcffx64,amd_fidelityfx_framegeneration_dx12,amd_fidelityfx_upscaler_dx12=n')
        app.need(env['WINEPREFIX']==str(prefix) and not prefix.exists(),'expected a fresh prefix')
        if dry:
            print('Built the provider probe without starting Wine.')
            return
        output={'sdk':SDK,'driver':app.sha(cfg['driver']),'tests':{}}
        def wine(*args):
            log=subprocess.run([engine/'wine',*args],cwd=tmp,env=env,stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT,timeout=60,text=True,errors='replace')
            if log.returncode:
                raise RuntimeError(f'Wine status {log.returncode} {log.stdout[-900:]}')
            return log.stdout
        try:
            wine('wineboot.exe','-i')
            for tag, lib, use_adapter in [('2.3-adapter',app.FG,True),('2.4-direct',OUT/FG,False),('2.4-adapter',OUT/FG,True)]:
                log=wine(exe,app.win(lib),app.win(PROJECT/'.local/fsr412'/UP),*([app.win(adapter)] if use_adapter else []))
                print(tag,log[-800:],flush=True)
                output['tests'][tag]=parse(log)
        finally:
            if prefix.is_dir() and not prefix.is_symlink():
                for option in ('-k','-w'):
                    subprocess.run([engine/'wineserver',option],env=env,check=option=='-w',timeout=30)
        app.need('f600000081000001' in output['tests']['2.3-adapter']['FG'],'4.0.1 control failed')
        (OUT/'providers.json').write_text(json.dumps(output,indent=2)+'\n')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--fetch',action='store_true',help='fetch missing, pinned files only')
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    if args.fetch:
        inputs(True)
    probe(args.dry_run)
