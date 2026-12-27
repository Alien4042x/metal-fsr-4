"""Schedule input in the hidden clouds scene. Keep original full-frame counters."""
import csv
import math
from pathlib import Path


def check(ok,message):
    if not ok:
        raise ValueError(message)


def ordered_hud_edits():
    return [
        ('   finish();\n   check(hudAllocator->Reset()',
         '   if(asyncHud){submitWithoutDrain();}else{finish();}\n   check(hudAllocator->Reset()'),
        ('encodeMs=elapsed(t0,Clock::now())*1000;finish();',
         '''encodeMs=elapsed(t0,Clock::now())*1000;
  if(asyncHud)need(pending&&list!=hudList,"missing ordered HUD list");
  finish();
  if(asyncHud)puts("HUD_ORDERED scene_then_hud=1");'''),
    ]


def instrument(src):
    edits=[
        (' void frame(float angle,',Path(__file__).with_name('preinput.hpp').read_text()+'\n void frame(float angle,'),
        ('keep(cubePSO);','''keep(cubePSO);
  auto mv=pd;mv.BlendState.IndependentBlendEnable=TRUE;
  mv.BlendState.RenderTarget[1]=mv.BlendState.RenderTarget[0];
  mv.BlendState.RenderTarget[0].RenderTargetWriteMask=0;
  check(d->CreateGraphicsPipelineState(&mv,IID_PPV_ARGS(&motionOnly)),"preserve sky");keep(motionOnly);'''),
        *ordered_hud_edits(),
        ('fsr.jitter();if(fsr.frames==0)','if(!earlySky){fsr.jitter();}if(fsr.frames==0)'),
        ('list->Reset(allocator,cubePSO)','list->Reset(allocator,earlySky?motionOnly:cubePSO)'),
        ('list->ClearRenderTargetView(cr,bg,0,nullptr);list->ClearRenderTargetView(mr,',
         'if(!earlySky){list->ClearRenderTargetView(cr,bg,0,nullptr);}list->ClearRenderTargetView(mr,'),
        ('float(RW),float(RH)};list->SetGraphicsRoot32BitConstants',
         'float(RW),float(RH),0,0,cameraX,prevX};list->SetGraphicsRoot32BitConstants'),
        ('list->ClearDepthStencilView(jitterDS,D3D12_CLEAR_FLAG_DEPTH,0,0,0,nullptr);list->ClearRenderTargetView(cr,bg,0,nullptr);',
         'if(!earlySky){list->ClearDepthStencilView(jitterDS,D3D12_CLEAR_FLAG_DEPTH,0,0,0,nullptr);list->ClearRenderTargetView(cr,bg,0,nullptr);}'),
        ('list->DrawInstanced(3,1,0,0);list->SetPipelineState(colorOnlyPSO);',
         'if(!earlySky){list->DrawInstanced(3,1,0,0);}list->SetPipelineState(colorOnlyPSO);'),
        ('latency.end(frames);',
         '''const char nextPolicy=frames+1<MaxFrames && (frames+1)%FramesPerProfile ?
       policy[((frames+1)%FramesPerProfile)/block]:'A';
   latency.end(frames,nextPolicy=='P'?0u:nextPolicy=='B'?2500u:~0u);
   if(nextPolicy=='P')puts("SKY_NEXT skip_gate=1");
   if(nextPolicy=='B')puts("SKY_HALF cap_us=2500");'''),
        ('const bool menuAB=',r'''char policy[33]{};
  const DWORD ways=GetEnvironmentVariableA("WF_CUBE_SCHEDULE",policy,sizeof(policy));
  need(ways>0&&ways<sizeof(policy)&&FramesPerProfile%ways==0,"bad input schedule");
  const bool replay=GetEnvironmentVariableA("WF_CUBE_REPLAY",nullptr,0)>0;
  const unsigned block=FramesPerProfile/ways;
  const bool menuAB='''),
        ('latency.start(frames);const auto frameStart=',r'''const auto cycle=latency.now();
   const char method=policy[(frames%FramesPerProfile)/block];
   s.earlySky=method=='L'||method=='F'||method=='P'||method=='B';
   s.asyncHud=method=='F'||method=='H'||method=='D'||method=='P'||method=='B';
   if(s.earlySky)s.skyBeforeInput();
   if((method=='G'||method=='D')&&!firstInProfile){
    // Reuse the initial 5 ms budget. Extend it only while >2 outputs are ahead.
    const auto& last=latency.rows[frames-1];
    if(last.budget==5000&&last.after+2<2*frames){
     while(latency.now()-last.returned<11000){
      UINT n=0;check(s.swap->GetLastPresentCount(&n),"preinput count");
      if(n+2>=2*frames)break;
      latency.pauseUntil(std::min(latency.now()+500,last.returned+11000));
     }
    }
   }
   latency.start(frames);
   const auto at=latency.rows[frames].begin;
   const float x=replay?0.f:float(.35*std::sin(double(at)*.000002));
   s.prevX=firstInProfile?x:s.cameraX;
   s.cameraX=x;
   printf("INPUT_SAMPLE %u %c %lld %lld %.9g %.9g\n",frames,method,cycle,at,x,s.prevX);
   const auto frameStart=''')]
    for old,new in edits:
        check(src.count(old)==1,'changed camera fixture: '+old[:60])
        src=src.replace(old,new)
    return src


def validate(records,log,schedule,count,replay=False):
    check(0<len(schedule)<=32 and not set(schedule)-set('AGLFHDPB') and count%len(schedule)==0,'bad schedule')
    block=count//len(schedule)
    lines=[line.split() for line in log.splitlines() if line.startswith('INPUT_SAMPLE ')]
    check(len(records)==len(lines)==count*5,'incomplete input trace')
    samples=[]
    prev=0
    for i,(r,line) in enumerate(zip(records,lines)):
        _,idx,mode,cycle,at,x,p=line
        x,p=float(x),float(p)
        age=int(at)-int(cycle)
        check(int(idx)==int(r['i'])==i and mode==schedule[i%count//block] and int(at)==int(r['start'])
              and (int(records[i-1]['released']) if i else 0)<=int(cycle)<=int(at)<=int(r['returned']),
              'wrong sample id, policy or timestamp')
        check(abs(x-(0 if replay else .35*math.sin(int(at)*.000002)))<1e-6 and
              abs(p-(prev if i%count else x))<1e-6,'invalid camera history')
        check(mode not in 'LFPB' or age>0,'missing sky completion')
        prev=x
        samples.append((mode,age/1000))
    expected=[]
    for i,(m,_) in enumerate(samples):
        if m=='P' and i%count:
            expected.append('SKY_NEXT')
            check(records[i-1]['before']==records[i-1]['after'],'unexpected wait before sky')
        if m=='B' and i%count:expected.append('SKY_HALF')
        expected.append('INPUT_SAMPLE')
        if m in 'FHDPB':expected.append('HUD_ORDERED')
    markers=[line.split()[0] for line in log.splitlines() if
             line.startswith('INPUT_SAMPLE ') or line.strip() in ('HUD_ORDERED scene_then_hud=1','SKY_NEXT skip_gate=1','SKY_HALF cap_us=2500')]
    check(markers==expected,'missing, extra or unordered HUD completion')
    return samples


def report(folder,schedule,count,replay=False):
    with (folder/'latency.csv').open() as f:
        records=list(csv.DictReader(f))
    log=(folder/'game.log').read_text(errors='replace')
    return validate(records,log,schedule,count,replay)
