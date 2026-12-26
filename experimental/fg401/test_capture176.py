"""Offline checks for saved --capture176 and optional --capture168-176 runs, with Wine mocked out."""
import json, os, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import probe
from test_verify import rejects
from verify import verify

def launch_controls(work):
    # A user shell variable must not turn on capture in an ordinary run.
    dummy=work/'fixture.bin'
    dummy.write_bytes(b'local stub')
    cfg=dict(loader=dummy,runtime=work,d3dmetal=work,assets=work,native=dummy,shaders=work)
    files={'scene_ffx_gamepath.hlsl':dummy,'fg401.exe':dummy}
    with patch.object(probe,'OUT',work), patch.dict(os.environ,WF_FG401_CAPTURE176='1',WF_FG401_CAPTURE168_176='1'), \
         patch.object(probe.subprocess,'run') as command:
        command.return_value.returncode=0
        for mode,n in [('fg',8),('fg',20),('fsr-only',20),('gpu-timing',20),('gpu-prefixes',101)]:
            run=(cfg,files,3440,1440,n,n==8,mode)
            probe.run(*run)
            assert 'WF_FG401_CAPTURE176' not in command.call_args.kwargs['env']
            assert 'WF_FG401_CAPTURE168_176' not in command.call_args.kwargs['env']
            if n==8:
                probe.run(*run,capture168_176=True)
                assert command.call_args.kwargs['env']['WF_FG401_CAPTURE168_176']=='1'
                assert 'WF_FG401_CAPTURE176' not in command.call_args.kwargs['env']
                rejects(probe.run,*run,True,True)
                probe.run(*run,capture176=True)
                assert command.call_args.kwargs['env']['WF_FG401_CAPTURE176']=='1'
                assert 'WF_FG401_CAPTURE168_176' not in command.call_args.kwargs['env']
            else:
                rejects(probe.run,*run,True)
                rejects(probe.run,*run,False,True)
        rejects(probe.run,cfg,files,1280,720,8,True,'fg',False,True)
        rejects(probe.run,cfg,files,1280,720,8,True,'fg',True)

def range_controls(work,path):
    lines=[]
    for pso in range(168,177):
        grid='112,1,1' if pso%2 else '14,90,1'
        lines.append(f'FG401_CAPTURE frame=4 step={pso+5} pso={pso} grid={grid} executed=196 '
                     f'u0=232915648 t0={0 if pso%2 else 10657152} b1=1472 same_views=1')
        (work/f'b1-{pso}.bin').symlink_to(path/'b1.bin')
    log=work/'cube.log'
    text='\n'.join(lines)
    log.write_text(text)
    rejects(probe.check_capture168_176,work)
    with (work/'u0-pre176.bin').open('wb') as f:
        f.write(b'fixture')
        f.truncate(232915648)
    data=probe.check_capture168_176(work)
    assert [row['t0_bound'] for row in data['steps']]==[True,False]*4+[True]
    for bad in [text+'\n'+lines[-1],text.replace('same_views=1','same_views=0',1),
                text.replace('t0=0','t0=10657152',1),text.replace('pso=168','pso=169',1),
                text.replace('step=173','step=174'),text.replace('112,1,1','14,90,1',1),
                text.replace('t0=10657152','t0=0',1),'\n'.join(reversed(lines)),
                text.replace('executed=196','executed=195',1)]:
        log.write_text(bad)
        rejects(probe.check_capture168_176,work)
    log.write_text(text)
    (work/'b1-169.bin').unlink()
    rejects(probe.check_capture168_176,work)
    (work/'b1-169.bin').write_bytes(bytes(1472))
    rejects(probe.check_capture168_176,work)

def main(path,group=None):
    assert verify(path)['generated']==8
    original=json.loads((path/'verified.json').read_text())['capture176']
    assert probe.check_capture176(path)==original
    if group:
        record=json.loads((group/'run.json').read_text())
        assert record['capture168_176'] and record['shader_build'].startswith('reference-')
        evidence=verify(group)
        evidence['capture168_176']=probe.check_capture168_176(group)
        assert evidence==json.loads((group/'verified.json').read_text())
        digests=evidence['capture168_176']['sha256']
        for old,new in [('u0-before','u0-pre176'),('u0-after','u0-after'),('t0','t0')]:
            assert original['sha256'][old]==digests[new]
        assert all(original['sha256']['b1']==digests[f'b1-{pso}'] for pso in range(168,177))
    data=(path/'cube.log').read_text(errors='replace')
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp)
        launch_controls(work)
        log=work/'cube.log'
        log.write_text(data)
        for name in ['t0.bin','u0-before.bin','u0-after.bin']:
            (work/name).symlink_to(path/name)
        rejects(probe.check_capture176,work)
        b1=work/'b1.bin'
        for invalid in [bytes(1472),b'1'*1471]:
            b1.write_bytes(invalid)
            rejects(probe.check_capture176,work)
        b1.write_bytes((path/'b1.bin').read_bytes())
        assert probe.check_capture176(work)==original
        for bad in [data+data,data.replace('executed=196','executed=195'),data.replace('pso=176','pso=177'),
                    data.replace('FG401_CAPTURE','MISSING'),data.replace('u0=232915648','u0=0')]:
            log.write_text(bad)
            rejects(probe.check_capture176,work)
        log.write_text(data)
        range_controls(work,path)
        log.write_text(data)
        (work/'u0-after.bin').unlink()
        (work/'u0-after.bin').symlink_to(path/'u0-before.bin')
        rejects(probe.check_capture176,work)
    print('PASS capture176 / capture168-176 validation and launcher isolation')

if __name__=='__main__':main(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
