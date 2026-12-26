"""Small host wait test on the Cube Wine runtime with a separate prefix."""
from pathlib import Path
import argparse
import re
import subprocess
import tempfile
from overlap import app, need


def check(log, mode):
    lines = [s for s in log.splitlines() if s.startswith('QUEUE_WAIT ')]
    need(len(lines)==3 and re.fullmatch(rf'QUEUE_WAIT POSTED type={mode} wait_ms=\d+\.\d+ suffix_ms=\d+\.\d+',lines[0])
         and lines[1]==f'QUEUE_WAIT DATA type={mode} before=13579bdf after=2468ace0 gpu=1,2 gate=0,1'
         and lines[2]==f'QUEUE_WAIT PASS type={mode}', 'fence result missing or failed')
    return lines


def run(folder, exe, dry):
    exe=exe.resolve(strict=True)
    need(exe.name=='test_queue_wait.exe' and exe.read_bytes()[:2]==b'MZ','wrong queue test')
    cfg=app.inputs()
    wine, server=(cfg['runtime']/'bin'/tool for tool in ('wine','wineserver'))
    with tempfile.TemporaryDirectory(dir=folder,prefix='wait-') as name:
        work=Path(name)
        prefix=work/'prefix'
        env=app.environment(work,cfg,prefix,exe.name)
        env={k:v for k,v in env.items() if not k.startswith(('WF_','METAL_','MLFG_','Enabled_','WINE_DXGI_PROXY_'))}
        env.update(WINEDLLOVERRIDES='mscoree,mshtml,winedbg.exe,winemenubuilder.exe=',
                   MTL_HUD_ENABLED='0',MTL_HUD_LOG_ENABLED='0',WINEDEBUG='-all')
        need(Path(env['WINEPREFIX'])==prefix and not prefix.exists() and prefix!=app.PREFIX, 'wrong prefix')
        if dry:return
        try:
            subprocess.run([wine,'wineboot.exe','-i'],env=env,cwd=work,check=True,timeout=45,
                           stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT)
            for mode in ('direct','compute'):
                with (folder/(mode+'-fence.log')).open('xb') as output:
                    rc=subprocess.run([wine,exe,mode],env=env,cwd=work,timeout=32,stdout=output,stderr=subprocess.STDOUT)
                print('exit',mode,rc.returncode)
        finally:
            if prefix.is_dir() and not prefix.is_symlink():
                subprocess.run([server,'-k'],env=env,timeout=15,check=False)
                subprocess.run([server,'-w'],env=env,timeout=30,check=True)
    for mode in ('direct','compute'):
        print(*check((folder/(mode+'-fence.log')).read_text(errors='replace'),mode),sep='\n')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('exe',type=Path)
    cli.add_argument('--dry-run',action='store_true')
    args=cli.parse_args()
    run(app.BASE/'overlap',args.exe,args.dry_run)
