"""Offline tail tests using saved cube runs, mock launches and synthetic tail records."""
import json, os, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import run
import probe
from test_verify import rejects

def launcher(work):
    dummy=work/'stub'
    dummy.write_bytes(b'local stub')
    (work/'fg401.exe').write_bytes(b'cube')
    cfg=dict(loader=dummy,runtime=work,d3dmetal=work,assets=work,native=dummy,
             shaders=work/'reference-test/fg401-shaders')
    files={'scene_ffx_gamepath.hlsl':dummy,'fg401.exe':work/'fg401.exe','amdxc64.dll':dummy}
    args=(cfg,files,3440,1440,8,True,'fg')
    with patch.object(probe,'OUT',work),patch.dict(os.environ,WF_FG401_TAIL='metal',WF_FG401_TAIL_LIB='wrong'), \
         patch.object(probe.subprocess,'run') as command:
        command.return_value.returncode=0
        probe.run(*args)
        assert not any(key.startswith('WF_FG401_TAIL') for key in command.call_args.kwargs['env'])
        assert command.call_args.kwargs['timeout']==100
        assert '--prefix-cache' in command.call_args.args[0]
        assert command.call_args.kwargs['env']['CROSSARCH_RUNTIME_DIR']==str(cfg['d3dmetal'])
        out=probe.run(*args,tail='control')
        env=command.call_args.kwargs['env']
        assert env['WF_FG401_TAIL']=='control' and 'WF_FG401_TAIL_LIB' not in env
        assert command.call_args.kwargs['timeout']==300
        assert json.loads((out/'run.json').read_text())['tail_sha256']=={}
        rejects(lambda:probe.run(*args,tail='metal'))
        rejects(lambda:probe.run(*args,capture176=True,tail='control'))
        (work/'tail/loops').mkdir(parents=True)
        for i in range(156,189):(work/f'tail/loops/{i}.metal').write_text(str(i))
        (work/'tail/tail.dylib').write_bytes(b'lib')
        out=probe.run(cfg,files,3440,1440,40,False,'gpu-timing',tail='metal')
        env=command.call_args.kwargs['env']
        assert env['WF_FG401_TAIL']=='metal' and env['WF_FG401_GPU_TIMING']=='1'
        assert env['WF_FG401_TAIL_LIB']=='\\??\\'+probe.win(work/'tail/tail.dylib')
        hashes=probe.tail_hashes()
        assert len(hashes)==34 and json.loads((out/'run.json').read_text())['tail_sha256']==hashes
        return hashes

def isolated_cache(work):
    prefix=work/'temporary-prefix'
    (prefix/'dosdevices').mkdir(parents=True)
    (prefix/'dosdevices/z:').symlink_to('/')
    package=work/'package'
    dll=package/'lib/wine/x86_64-windows'/probe.LOADER
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b'proxy')
    fixture=work/'game'
    fixture.mkdir()
    original=fixture/probe.LOADER
    original.write_bytes(b'original')
    env=dict(os.environ,WINEPREFIX=str(prefix))
    env.pop('WINE_X64_TRANSLATOR',None)
    command=[sys.executable,probe.ROOT/'tools/fsr4-env.py','--prefix-cache','--game',fixture,
             '--package',package,'--library',dll,'--',sys.executable,'-c',
             'import os;print(os.environ["METAL_FSR4_ORIGINAL_LOADER_MAP"])']
    mapping=subprocess.check_output(command,env=env,text=True).strip().split('|')
    staged,=(prefix/'.fsr4-env').glob('*/wf_original_fidelityfx_loader_dx12.dll')
    assert staged.read_bytes()==b'original' and mapping==[probe.win(original),probe.win(staged)]
    assert subprocess.check_output(command,env=env,text=True).strip().split('|')==mapping

def records(kind,n):
    counts='dx12=158 metal=33 bytes=67108864' if kind=='metal' else 'dx12=191 metal=0 bytes=0'
    native='31.000000' if kind=='metal' else '0.000000'
    pipelines=''.join(f'TAIL_PIPELINE pso={p} width=32\n' for p in range(156,189)) if kind=='metal' else ''
    return pipelines+''.join(f'FG401_TAIL frame={i} mode={kind} prepare=5 {counts} wall_ms={100+i}.000000 native_ms={native}\n'
                   for i in range(n))

def parser():
    text='FG401_DRAIN elapsed_s=6.000000000\n'+records('metal',40)
    def check(s):return run.check_log(s,'metal',40,False)
    assert check(text)['generation_wall_median_ms']==122
    for old,bad in [('frame=0','frame=1'),('prepare=5','prepare=4'),('metal=33','metal=32'),
                    ('dx12=158','dx12=159'),('bytes=67108864','bytes=0'),('bytes=67108864','bytes=1'),('bytes=67108864','bytes=67108863'),
                    ('bytes=67108864','bytes=232915649'),('mode=metal','mode=control'),
                    ('31.000000','0.000000'),('31.000000','200.000000'),('100.000000','nan')]:
        rejects(check,text.replace(old,bad,1))
    rejects(check,text.replace('elapsed_s=6','elapsed_s=1'))
    rejects(check,text+text)
    rejects(check,text.replace('pso=188','pso=187'))
    rejects(check,text+'BRIDGE_UPSTREAM_TIMEOUT')
    rejects(check,text+'FG401_IMAGE frame=0 sha256='+'1'*64)
    rejects(check,text.split('\n',1)[1])
    rejects(run.check_log,records('control',8),'control',8,True)

def fixture(work,index,kind,cap,timing,hashes):
    path=work/str(index)
    path.mkdir()
    source=cap if index<2 else timing
    rec=json.loads((source/'run.json').read_text())
    rec.pop('capture176',None)
    (path/'fixture').symlink_to(cap/'fixture')
    rec.update(tail=kind,started_ns=index+1,tail_sha256=hashes if kind=='metal' else {},
               adapter_sha256=run.digest(path/'fixture/amdxc64.dll'),loader_sha256='1'*64,
               cube_sha256=run.digest(path/'fixture/fg401.exe'))
    (path/'run.json').write_text(json.dumps(rec))
    (path/'frames.csv').write_bytes((source/'frames.csv').read_bytes())
    text='\n'.join(line for line in (source/'cube.log').read_text(errors='replace').splitlines()
                   if not line.startswith('FG401_CAPTURE'))+'\n'+records(kind,rec['frames'])
    if index<2:
        # Keep saved SDK logs, synthesize sparse payloads so tests can run after archiving real captures.
        for name,value in [('u0-before.bin',1),('u0-after.bin',2),('prev.rgba',64),
                           ('generated.rgba',128),('current.rgba',192)]:
            with (path/name).open('xb') as f:
                f.write(bytes([value]))
                f.truncate(run.SCRATCH if name.endswith('.bin') else 3440*1440*4)
        (path/'moving-scene-rgba8.bin').symlink_to(path/'current.rgba')
        sha=run.digest(path/'generated.rgba')
        text+=''.join(f'FG401_IMAGE frame={i} sha256={sha}\n' for i in range(8))
    (path/'cube.log').write_text(text)
    _,result,_=run.validate(path)
    (path/'verified.json').write_text(json.dumps(result))
    return path

def main():
    parser()
    cap=probe.OUT/'cube-3440-frlgb1lq'
    timing=probe.OUT/'cube-3440-ngaiognu'
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp).resolve()
        isolated_cache(work)
        hashes=launcher(work)
        paths=[fixture(work,i,k,cap,timing,hashes) for i,k in enumerate(['control','metal','control','metal','metal','control'])]
        result=run.compare(paths)
        assert result['generation_wall_median_ms']['reference']==122 and result['native_median_ms']==[31,31]
        def bad_replay(*args):
            return dict(dispatches=[33,33],input_delta_bytes=0,output_mismatch_bytes=[0,1])
        rejects(lambda:run.compare(paths,replay=bad_replay))
        with (paths[1]/'u0-before.bin').open('r+b') as f:
            f.write(b'X')
        _,changed,_=run.validate(paths[1])
        summary=paths[1]/'verified.json'
        original=summary.read_bytes()
        summary.write_text(json.dumps(changed))
        rejects(run.compare,paths)
        with (paths[1]/'u0-before.bin').open('r+b') as f:
            f.write(bytes([1]))
        summary.write_bytes(original)
        rejects(run.compare,paths[:-1]+[paths[2]])
        rejects(run.compare,paths[:3]+[paths[4],paths[3],paths[5]])
        log=paths[1]/'cube.log'
        text=log.read_text()
        log.write_text(text.replace('FG401_IMAGE frame=4 sha256=','FG401_IMAGE frame=4 sha256=f',1))
        rejects(run.validate,paths[1])
        log.write_text(text)
        log=paths[2]/'cube.log'
        text=log.read_text()
        log.write_text(text.replace('FG401_GPU frame=0','FG401_GPU frame=1',1))
        rejects(run.validate,paths[2])
        log.write_text(text)
        csv=paths[2]/'frames.csv'
        data=csv.read_text()
        csv.write_text(data.replace('0.010833333','0.210833333',1))
        rejects(run.validate,paths[2])
        csv.write_text(data)
        record=paths[4]/'run.json'
        data=json.loads(record.read_text())
        data['tail_sha256']['loops/161.metal']='f'*64
        record.write_text(json.dumps(data))
        rejects(run.compare,paths)
    print('PASS tail launcher, saved logs with synthetic tail records, ABBA and rejection cases')

if __name__=='__main__':main()
