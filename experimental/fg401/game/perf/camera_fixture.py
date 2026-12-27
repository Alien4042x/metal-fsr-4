"""Bind a synthetic KCD2 CBPerViewGlobal in hidden Cube draws.

The original Cube shader still uses b0, space0. The direct b0, space1 root
descriptor exercises extraction by DXGI. Check all source views and compare
the sampled FG payloads against the same zero-based Cube input frames.
Alternate the Cube MRT+DSV route and a single motion RTV without a DSV.
"""
import argparse
import csv
import json
import math
from pathlib import Path
import re
import sys
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'fsr412'))
import kcd

fixture, smoke, app, need = kcd.fixture, kcd.smoke, kcd.app, kcd.need
COUNT = 24
SETTINGS = dict(METAL_FG401_CAMERA='kcd2', METAL_FG401_LATENCY='3', METAL_FG401_UI_CORRECTION='1')

CAMERA = r'''
 ID3D12Resource* perView=nullptr;
 ID3D12PipelineState* motionPass=nullptr;
 void bindCamera(unsigned frame){
  // The scene fence completes before the next frame can overwrite this CB.
  float cb[1280/4]{};
  const float yaw=(float(frame)-1.5f)/32.f, c=std::cos(yaw), s=std::sin(yaw);
  const float right[]={c,-s,0}, up[]={0,0,1}, forward[]={s,c,0};
  const float yy=1.f/std::tan(.857033f*.5f), xx=yy*RH/RW;
  const float zn=.05f, zf=8000.f;
  auto position=[&](unsigned offset,unsigned i){
   cb[offset/4]=100.f+i/32.f;cb[offset/4+1]=-32.f+i/64.f;cb[offset/4+2]=3.f+i/128.f;
  };
  position(464,frame?frame-1:0);
  position(544,frame);
  for(unsigned i=0;i<3;++i){
   // Pixel X points right, pixel Y points down. At viewport center the
   // reconstructed ray is forward, opposite CV_CameraFrontVector.
   float* row=cb+480/4+4*i;
   row[0]=2.f*right[i]/(RW*xx);row[1]=-2.f*up[i]/(RH*yy);
   row[2]=forward[i]-.5f*(RW*row[0]+RH*row[1]);row[3]=cb[544/4+i];
   cb[560/4+i]=right[i];cb[576/4+i]=-forward[i];cb[592/4+i]=up[i];
  }
  cb[608/4]=float(RW);cb[612/4]=float(RH);cb[616/4]=1.f/RW;cb[620/4]=1.f/RH;
  cb[672/4]=zn;cb[676/4]=zf;
  float* proj=cb+1072/4;
  proj[0]=xx;proj[5]=yy;proj[10]=zn/(zn-zf);proj[11]=zn*zf/(zf-zn);proj[14]=1;
  void* cpu=nullptr;D3D12_RANGE empty{};
  check(perView->Map(0,&empty,&cpu),"map camera");
  std::memcpy(cpu,cb,sizeof(cb));perView->Unmap(0,nullptr);
  const auto va=perView->GetGPUVirtualAddress();
  need(va && !(va%256),"unaligned camera GPU address");
  list->SetGraphicsRootConstantBufferView(1,va);
  char line[384];DWORD written=0;
  const int n=std::snprintf(line,sizeof(line),
   "KCD_CAMERA_EXPECT frame=%u va=%llx pos=%.9g,%.9g,%.9g prev=%.9g,%.9g,%.9g "
   "right=%.9g,%.9g,0 up=0,0,1 forward=%.9g,%.9g,0\n",
   frame,static_cast<unsigned long long>(va),cb[544/4],cb[548/4],cb[552/4],
   cb[464/4],cb[468/4],cb[472/4],c,-s,s,c);
  fflush(stdout);
  need(n>0&&size_t(n)<sizeof(line)&&WriteFile(GetStdHandle(STD_OUTPUT_HANDLE),line,DWORD(n),
       &written,nullptr)&&written==DWORD(n),"camera oracle log");
 }
'''


def scene(source, timing=False):
    edits = [
        ('struct Scene {', 'struct Scene {' + CAMERA),
        ('rd.NumParameters=1;rd.pParameters=&rp;', '''
  D3D12_ROOT_PARAMETER params[2]={rp,{}};
  params[1].ParameterType=D3D12_ROOT_PARAMETER_TYPE_CBV;
  params[1].Descriptor.ShaderRegister=0;params[1].Descriptor.RegisterSpace=1;
  params[1].ShaderVisibility=D3D12_SHADER_VISIBILITY_ALL;
  rd.NumParameters=2;rd.pParameters=params;'''),
        ('rd.pParameters=&tr;', 'rd.NumParameters=1;rd.pParameters=&tr;'),
        ('hud=buffer(512*sizeof(V),D3D12_HEAP_TYPE_UPLOAD);',
         'perView=buffer(1280,D3D12_HEAP_TYPE_UPLOAD);\n  hud=buffer(512*sizeof(V),D3D12_HEAP_TYPE_UPLOAD);'),
        ('keep(cubePSO);', '''keep(cubePSO);
  {
   auto motionDesc=pd;
   auto motionPs=shader("MotionOnlyPS","ps_5_0");
   motionDesc.PS={motionPs->GetBufferPointer(),motionPs->GetBufferSize()};
   motionDesc.NumRenderTargets=1;
   motionDesc.RTVFormats[0]=DXGI_FORMAT_R16G16_FLOAT;
   motionDesc.RTVFormats[1]=motionDesc.DSVFormat=DXGI_FORMAT_UNKNOWN;
   motionDesc.DepthStencilState.DepthEnable=FALSE;
   motionDesc.DepthStencilState.DepthWriteMask=D3D12_DEPTH_WRITE_MASK_ZERO;
   check(d->CreateGraphicsPipelineState(&motionDesc,IID_PPV_ARGS(&motionPass)),"motion prepass");
   keep(motionPass);
  }'''),
        ('list->SetGraphicsRootSignature(root);float settings',
         'list->SetGraphicsRootSignature(root);if(!(fsr.frames%2))bindCamera(fsr.frames);float settings'),
        ('  // Original mesh/camera/fragment shader;', '''  if(fsr.frames%2){
   list->OMSetRenderTargets(1,&mr,FALSE,nullptr);
   list->SetPipelineState(motionPass);
   bindCamera(fsr.frames);
   list->DrawInstanced(36,1,0,0);
  }
  // Original mesh/camera/fragment shader;'''),
    ]
    if timing:
        # Keep the original stress test's draw order. Share its horizontal
        # input with the view buffer, with no second draw and no per-frame log.
        binding=CAMERA[:CAMERA.index('  char line[')]+' }\n'
        binding=binding.replace('unsigned frame','').replace('(float(frame)-1.5f)/32.f','0.f')
        binding=binding[:binding.index('  auto position=')]+'''
  cb[464/4]=prevX; cb[468/4]=-4.f;
  cb[544/4]=cameraX; cb[548/4]=-4.f;
''' + binding[binding.index('  for(unsigned i=0;i<3;++i)'):]
        edits=[('struct Scene {','struct Scene {'+binding),*edits[1:4],
               ('list->SetGraphicsRootSignature(root);float settings',
                'list->SetGraphicsRootSignature(root);bindCamera();float settings')]
    for old, new in edits:
        need(source.count(old) == 1, 'unexpected Cube camera fixture source ' + old)
        source = source.replace(old, new)
    return source


def check_vectors(fields, expected, tolerance, frame, source):
    need(len(fields) == len(expected), f'incomplete {source} camera at frame {frame}')
    result = {}
    for field, (name, value) in zip(fields, expected.items()):
        key, raw = field.split('=')
        actual = tuple(map(float, raw.split(',')))
        need(key == name and len(actual) == 3 and math.dist(actual, value) <= tolerance,
             f'wrong {source} {name} at frame {frame}, expected {value}, got {field}')
        result[key] = actual
    return result


def check_samples(log, trace, *, cached_ring=False):
    def position(j):
        return (100 + j/32, -32 + j/64, 3 + j/128)

    lines = [line.split() for line in log.splitlines() if 'KCD_CAMERA_EXPECT' in line]
    need(len(lines) == COUNT, 'incomplete camera oracle')
    addresses = []
    views = {}
    for i, line in enumerate(lines):
        need(line[:2] == ['KCD_CAMERA_EXPECT', f'frame={i}'] and len(line) == 8
             and line[2].startswith('va='), f'invalid camera marker at frame {i}')
        va = int(line[2][3:], 16)
        need(va > 0 and va % 256 == 0, 'invalid camera address')
        addresses.append(va)
        yaw = (i - 1.5) / 32
        s, c = math.sin(yaw), math.cos(yaw)
        expected = dict(pos=position(i), prev=position(max(0, i-1)),
                        right=(c, -s, 0), up=(0, 0, 1), forward=(s, c, 0))
        sample = check_vectors(line[3:], expected, 1e-6, i, 'Cube')
        if i < 5 or i % 120 == 0:
            view = dict(pos=sample['pos'])
            for name in ('right', 'up', 'forward'):
                axis = sample[name]
                length = math.hypot(*axis)
                view[name] = tuple(x/length for x in axis)
            views[i] = view
    if cached_ring:
        need(len(set(addresses))==2 and addresses[0]<addresses[2] and
             all(va==addresses[2 if i%3==2 else 0] for i,va in enumerate(addresses)),
             'wrong cached camera rotation')
    else:
        need(len(set(addresses)) == 1, 'camera upload buffer changed')
    payloads = [line for line in trace.splitlines() if 'CAMERA_PAYLOAD' in line]
    need(len(payloads) == len(views), f'expected {len(views)} FG camera payloads, got {len(payloads)}')
    pids = set()
    for line, (i, view) in zip(payloads, views.items()):
        match = re.fullmatch(r'KCD_FG401 pid=(\d+) ms=\d+ CAMERA_PAYLOAD id=(\d+) (.+)', line)
        need(match and int(match[2]) == i, f'missing or unordered FG camera at frame {i}')
        pids.add(match[1])
        check_vectors(match[3].split(), view, 1e-5, i, 'FG')
    need(len(pids) == 1, 'FG camera payloads from multiple processes')
    return len(views)


def verify(folder, dll, pair,diagnostics=False):
    record = json.loads((folder / 'check.json').read_text())
    need(not record['visible'] and record['diagnostics']==diagnostics
         and SETTINGS.items() <= record['environment'].items(), 'wrong camera fixture settings')
    with patch.object(kcd, 'TARGET', pair.resolve(strict=True)), \
            patch.object(smoke, 'QUALITY_PROFILES', (smoke.KCD_PROFILES[0],)), \
            kcd.lite_fixture(COUNT, scene):
        fixture.verify(folder, dll=dll, pinned=kcd.PIN, diagnostics=diagnostics)
    log = (folder / 'game.log').read_text(errors='replace')
    trace = (folder / 'dxgi.log').read_text()
    samples = check_samples(log, trace)
    linked = re.findall(r' CAMERA frame=(\d+) render=1720x720 status=candidate prepared=1 layout=544 linked=(\d) admitted=1 ', trace)
    need(linked == [(str(i), str(int(i>0))) for i in range(12)]
         and 'CAMERA_MISS' not in trace and 'camera=static-test' not in trace
         and trace.count(' INPUT_POLICY enabled='+SETTINGS['METAL_FG401_LATENCY']+' ') == 1 and ' INPUT_PACE id=' in trace
         and log.count('TRANSFER_MAP lifetime=context') == 1, 'incomplete camera, pacing or transfer evidence')
    if dll.resolve() == kcd.CHECK/'world-camera/dxgi.dll' and pair.resolve() == kcd.CHECK/'response-transfer':
        need(SETTINGS['METAL_FG401_LATENCY']=='3','unexpected game pacing')
        need(record['loader']==app.sha(pair/app.probe.LOADER) and
             record['native']==app.sha(pair/'native.dylib'), 'different transfer build')
        proof = {k: record[k] for k in ('loader', 'native', 'dxgi', 'tail', 'provider', 'driver')}
        proof.update(graph=app.sha(kcd.BASE/'matrix/graph.json'), rcas=app.sha(kcd.BASE/'cube/rcas.metal'))
        (dll.parent/'verified.json').write_text(json.dumps(proof, indent=2)+'\n')
    print(f'Checked {COUNT} Cube camera inputs and {samples} matching FG camera payloads')


def broken_view(source):
    # One invalid orientation, then the original path must recover in place.
    code = scene(source)
    for old,new in (('std::memcpy(cpu,cb,sizeof(cb));',
                     'if(frame==2)cb[560/4]=0;std::memcpy(cpu,cb,sizeof(cb));'),
                    ('s.reportHudProbe(CheckAllProfiles?frames:0);','s.reportHudProbe(frames-1);'),
                    ('count==2*frames&&stats.PresentCount==count','count==2*frames-1&&stats.PresentCount==count')):
        need(code.count(old)==1, 'unexpected failure control source')
        code=code.replace(old,new)
    return code


def verify_recovery(folder):
    with (folder/'cadence.csv').open() as f:
        rows=list(csv.DictReader(f))
    need(len(rows)==COUNT, 'incomplete recovery run')
    for i,r in enumerate(rows):
        need(int(r['game_ok'])==i+1 and int(r['generated'])==int(r['captured'])==i+1-int(i>=2)
             and r['failures']==r['missing']==r['other_status']=='0', f'bad recovery at input {i}')
    trace=(folder/'dxgi.log').read_text()
    game=(folder/'game.log').read_text(errors='replace')
    need(trace.count('CAMERA_MISS ')==1 and 'action=original reason=basis' in trace and
         'CAMERA_PAYLOAD id=2 ' not in trace and 'CAMERA_PAYLOAD id=3 pos=100.09375,' in trace and
         'camera=static-test' not in trace and ' ERROR ' not in trace and ' ASYNC_FALLBACK ' not in trace and
         'PASS direct_ffx_cube frames=24 ' in game, 'wrong camera rejection or recovery')
    print('Invalid basis skipped only input 2. Verified 24 originals and 23 generated frames.')


def schedule(method,blocks=4):
    need(method in ('A','Q','AAQQ','QQAA'),'unsupported renderer schedule')
    need(2<=blocks<=32 and blocks%2==0 and (len(method)==1 or blocks==4),'unpaired stress blocks')
    return method*blocks if len(method)==1 else method


def verify_stress(folder,method='A',blocks=4):
    order=schedule(method,blocks)
    count=len(order)*96
    log=(folder/'game.log').read_text(errors='replace')
    trace=(folder/'dxgi.log').read_text()
    samples=re.findall(r'INPUT_SAMPLE (\d+) ([AQ]) \d+ \d+ ([^ ]+) ',log)
    need([(int(i),m) for i,m,_ in samples]==[(i,order[i//96]) for i in range(count)],'wrong renderer schedule')
    xs={int(i):float(x) for i,_,x in samples}
    need(len(xs)==count and len(set(xs.values()))>100 and 'CAMERA_MISS' not in trace
         and 'camera=static-test' not in trace and ' incomplete' not in trace, 'incomplete moving camera')
    payloads=re.findall(r'CAMERA_PAYLOAD id=(\d+) pos=([^,]+),-4,0 ',trace)
    need([int(i) for i,_ in payloads]==[*range(5),*range(120,count,120)]
         and all(abs(xs[int(i)]-float(x))<1e-6 for i,x in payloads), 'stale camera payload')
    frames=re.findall(r' CAMERA frame=(\d+) render=1720x720 status=candidate prepared=1 layout=544 linked=(\d) admitted=1 ',trace)
    need(frames==[(str(i),str(int(i>0))) for i in [*range(12),*range(119,count,120)]], 'discontinuous view history')


def stress_test(name, dll, pair, dry, mode, method='A', pacing_mode='default', timeline=False,blocks=4):
    order=schedule(method,blocks)
    import lead
    prepare=smoke.prepare
    transform=lead.scene
    def stage(*args):
        fx,prefix,env=prepare(*args)
        env['METAL_FG401_CAMERA']='kcd2'
        return fx,prefix,env
    def instrument(*args,**kwargs):
        return scene(transform(*args,**kwargs),timing=True)
    with patch.object(kcd,'TARGET',pair.resolve(strict=True)), patch.object(smoke,'prepare',stage), \
            patch.object(lead,'scene',instrument):
        lead.run(name,order,96,dry,queue_mode=mode,dll=dll,stress=True,pacing_mode=pacing_mode,gpu_timeline=timeline)
    if not dry:
        verify_stress(app.run_dir(name,'smoke-runs'),method,blocks)


def run(name, dll, pair, dry, reject=False, diagnostics=False):
    need(not (diagnostics and reject), 'conflicting camera probes')
    prepare = smoke.prepare
    def stage(*args):
        fx, prefix, env = prepare(*args)
        env.update(SETTINGS)
        shader=fx/'scene_ffx_gamepath.hlsl'
        need(not shader.is_symlink() and shader.stat().st_nlink==1, 'private scene shader required')
        with shader.open('a') as f:
            f.write('\nfloat2 MotionOnlyPS(VsOut input) : SV_Target0 {return input.motion;}\n')
        return fx, prefix, env

    with patch.object(kcd, 'TARGET', pair.resolve(strict=True)), \
            patch.object(smoke, 'QUALITY_PROFILES', (smoke.KCD_PROFILES[0],)), \
            patch.object(smoke, 'prepare', stage), kcd.lite_fixture(COUNT, broken_view if reject else scene):
        args = [name, '--dll', str(dll), '--pinned', str(kcd.PIN), '--archive', str(kcd.ARC)]
        if diagnostics:args.append('--diagnostics')
        if reject and not dry:
            folder=app.run_dir(name,'smoke-runs')
            fixture.launch(folder,dll.resolve(strict=True),kcd.PIN,False,False,False,kcd.ARC)
            verify_recovery(folder)
            return
        fixture.main(args + (['--dry-run'] if dry else []))
    if not dry:
        verify(app.run_dir(name, 'smoke-runs'), dll, pair, diagnostics)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('name')
    cli.add_argument('--dll', type=Path, required=True)
    cli.add_argument('--pair', type=Path, required=True)
    cli.add_argument('--dry-run', action='store_true', help='build and stage without starting Wine')
    modes=cli.add_mutually_exclusive_group()
    modes.add_argument('--reject', action='store_true', help='verify one invalid view and immediate recovery')
    modes.add_argument('--stress', type=int, choices=(0,3,4), help='run the input test with the selected DXGI pacing')
    args = cli.parse_args()
    if args.stress is None:
        run(args.name, args.dll, args.pair, args.dry_run, args.reject)
    else:
        stress_test(args.name, args.dll, args.pair, args.dry_run, args.stress)
