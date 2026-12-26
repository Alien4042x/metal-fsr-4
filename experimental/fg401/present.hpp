#pragma once
#include "../../src/runtime/fsr_frame_generation_bridge.hpp"
#include "fg_shader_cache.hpp"
#include "capture176.hpp"
#include "tail/live.hpp"
#include "tail/pace.hpp"
#include <wrl/client.h>

// Direct SDK test only. The camera in this scene is fixed at the origin.
// Read back both neighbours and the intermediate image before presentation.
struct SceneFrameGeneration final: FrameGenerationBridge {
 static constexpr bool nativeProxyTest=false,hudlessTest=false;
 void recordHudless(ID3D12Resource*) {}
 using Buffer=Microsoft::WRL::ComPtr<ID3D12Resource>;
 Buffer samples[3];
 UINT rowBytes=0;
 std::atomic<unsigned> captured{0},generatedPresents{0};
 bool readback=false,fsrOnly=false;
 unsigned directPresents=0;
 // One cube, one provider per process. Instrument only the direct SDK test.
 inline static SceneFrameGeneration* timed=nullptr;
 PfnFfxDispatch sdkDispatch=nullptr;
 Microsoft::WRL::ComPtr<ID3D12QueryHeap> stamps;
 Buffer ticks;
 UINT64 frequency=0;
 static constexpr UINT stride=2;
 std::vector<FgGroupList::Trace> traces;
 static ffxReturnCode_t captureDispatch(ffxContext* ctx,const ffxDispatchDescHeader* desc){
  auto& capture=*FgCapture176::active;
  if(desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2){
   auto pre=*reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
   if(pre.frameID==capture.frame&&pre.commandList){
    FgGroupList proxy(static_cast<ID3D12GraphicsCommandList*>(pre.commandList),capture.trace,UINT_MAX);
    pre.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
    auto rc=timed->sdkDispatch(ctx,&pre.header);
    capture.trace.prepared=capture.trace.count;
    return rc;
   }
  }else if(desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION){
   auto fg=*reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
   if(fg.frameID==capture.frame&&fg.commandList&&ctx==&timed->context){
    FgCapture176::List proxy(static_cast<ID3D12GraphicsCommandList*>(fg.commandList),capture);
    fg.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
    return timed->sdkDispatch(ctx,&fg.header);
   }
  }
  return timed->sdkDispatch(ctx,desc);
 }
 static ffxReturnCode_t tailDispatch(ffxContext* ctx,const ffxDispatchDescHeader* desc){
  auto& t=*TailTrial::active;
  auto& s=*timed;
  if(desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2){
   auto pre=*reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
   need(pre.commandList&&pre.frameID<t.frames.size(),"tail prepare input");
   auto& trace=t.frames[pre.frameID].trace;
   FgGroupList proxy(static_cast<ID3D12GraphicsCommandList*>(pre.commandList),trace);
   pre.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
   auto rc=s.sdkDispatch(ctx,&pre.header);
   trace.prepared=trace.count;
   need(trace.prepared==5,"tail prepare steps");
   return rc;
  }
  if(desc->type!=FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION)return s.sdkDispatch(ctx,desc);
  auto fg=*reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
  auto* cmd=static_cast<ID3D12GraphicsCommandList*>(fg.commandList);
  need(cmd&&ctx==&s.context&&fg.frameID<t.frames.size()&&!t.pending.load(),"tail dispatch input");
  t.current=UINT(fg.frameID);
  auto& frame=t.frames[t.current];
  need(frame.trace.count==5&&frame.trace.prepared==5,"tail prepare missing");
  const UINT pos=s.stride*t.current;
  if(s.ticks)cmd->EndQuery(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos);
  TailTrial::List proxy(cmd,t,frame);
  fg.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
  auto rc=s.sdkDispatch(ctx,&fg.header);
  need(frame.trace.count==196&&frame.intercepted==tail401::count+tail401::earlyCount,"tail command count");
  if(s.ticks){
   cmd->EndQuery(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos+1);
   cmd->ResolveQueryData(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos,2,s.ticks.Get(),pos*sizeof(UINT64));
  }
  t.pending.store(cmd,std::memory_order_release);
  return rc;
 }
 static ffxReturnCode_t measure(ffxContext* ctx,const ffxDispatchDescHeader* desc){
  auto& s=*timed;
  // Prepare records on the application list, before FSR and the swapchain
  // complete. Identify its dispatches, but never span both lists with a timer.
  if(!s.traces.empty()&&desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2){
   auto pre=*reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
   if(!pre.commandList||pre.frameID>=MaxFrames)return FFX_API_RETURN_ERROR_PARAMETER;
   auto& trace=s.traces[pre.frameID];
   FgGroupList proxy(static_cast<ID3D12GraphicsCommandList*>(pre.commandList),trace);
   pre.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
   auto rc=s.sdkDispatch(ctx,&pre.header);
   trace.prepared=trace.count;
   return rc;
  }
  if(desc->type!=FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION)
   return s.sdkDispatch(ctx,desc);
  const auto* fg=reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
  auto* cmd=static_cast<ID3D12GraphicsCommandList*>(fg->commandList);
  if(!cmd||ctx!=&s.context||fg->frameID>=MaxFrames)return FFX_API_RETURN_ERROR_PARAMETER;
  const UINT pos=s.stride*UINT(fg->frameID);
  cmd->EndQuery(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos);
  ffxReturnCode_t rc;
  if(s.traces.empty())rc=s.sdkDispatch(ctx,desc);
  else {
   auto& trace=s.traces[fg->frameID];
   const bool valid=trace.prepared==FgGroupList::prepareSteps&&trace.count==trace.prepared;
   FgGroupList proxy(cmd,trace,FgGroupList::limit(UINT(fg->frameID)));
   auto view=*fg;view.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
   rc=s.sdkDispatch(ctx,&view.header);
   if(!valid||trace.count!=FgGroupList::steps){
    printf("FG401_GROUP_COUNT frame=%llu prepare=%u total=%u\n",(unsigned long long)fg->frameID,trace.prepared,trace.count);
    return rc;
   }
  }
  cmd->EndQuery(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos+s.stride-1);
  cmd->ResolveQueryData(s.stamps.Get(),D3D12_QUERY_TYPE_TIMESTAMP,pos,2,s.ticks.Get(),pos*sizeof(UINT64));
  return rc;
 }
 void wrapSwap(IDXGISwapChain4*& original,ID3D12CommandQueue* queue){
  if(fsrOnly){swap=original;return;}
  if(TailTrial::active && !readback){
   static Fg401Pace pace;pace.start(original);
  }
  FrameGenerationBridge::wrapSwap(original,queue);
  if(Fg401Pace::current)Fg401Pace::current->wrapped(original);
  if(TailTrial::active){
   need(!asyncWorkloads&&!timed&&!GetEnvironmentVariableA("WF_FG401_PREFIXES",nullptr,0),
        "tail requires synchronous full FG");
   TailTrial::active->observeQueue(queue);
   if(readback){
    timed=this;sdkDispatch=dispatch;dispatch=tailDispatch;
    return;
   }
   need(GetEnvironmentVariableA("WF_FG401_GPU_TIMING",nullptr,0),"missing tail timer");
  }else if(FgCapture176::active){
   need(!asyncWorkloads&&!timed&&readback&&!GetEnvironmentVariableA("WF_FG401_GPU_TIMING",nullptr,0),
        "capture176 requires synchronous pixel test");
   timed=this;sdkDispatch=dispatch;dispatch=captureDispatch;
   return;
  }
  if(!GetEnvironmentVariableA("WF_FG401_GPU_TIMING",nullptr,0))return;
  need(!asyncWorkloads&&!timed&&!readback,"FG401 timing requires one synchronous queue");
  check(queue->GetTimestampFrequency(&frequency),"FG401 timestamp frequency");
  need(frequency>0,"FG401 missing timestamp frequency");
  if(GetEnvironmentVariableA("WF_FG401_PREFIXES",nullptr,0)){
   need(!Visible&&MaxFrames==FgGroupList::frames,"hidden prefix profile only");
   FgGroupList::profileFront=GetEnvironmentVariableA("WF_FG401_FRONT_COST",nullptr,0)>0;
   if(FgGroupList::profileFront)puts("FG401_FRONT_COST first=2 last=90");
   puts("FG401_PROFILE_ONLY partial_dispatches=1");
   traces.resize(MaxFrames);
  }
  D3D12_QUERY_HEAP_DESC desc{};desc.Type=D3D12_QUERY_HEAP_TYPE_TIMESTAMP;desc.Count=stride*MaxFrames;
  check(providerDevice->CreateQueryHeap(&desc,IID_PPV_ARGS(stamps.GetAddressOf())),"FG401 timestamp heap");
  D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_READBACK;
  D3D12_RESOURCE_DESC b{};b.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
  b.Width=desc.Count*sizeof(UINT64);b.Height=b.DepthOrArraySize=b.MipLevels=b.SampleDesc.Count=1;
  b.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
  check(providerDevice->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&b,D3D12_RESOURCE_STATE_COPY_DEST,
        nullptr,IID_PPV_ARGS(ticks.GetAddressOf())),"FG401 timestamp buffer");
  timed=this;sdkDispatch=dispatch;dispatch=TailTrial::active?tailDispatch:measure;
 }
 HRESULT presentFrame(UINT interval,UINT flags){
  auto hr=FrameGenerationBridge::presentFrame(interval,flags);
  if(fsrOnly&&hr==S_OK)++directPresents;
  return hr;
 }
 void init(ID3D12Device* device){
  fsrOnly=GetEnvironmentVariableA("WF_FG401_FSR_ONLY",nullptr,0)>0;
  if(fsrOnly){
   need(!GetEnvironmentVariableA("WF_FG401_PIXELS",nullptr,0)&&
        !GetEnvironmentVariableA("WF_FG401_GPU_TIMING",nullptr,0)&&
        !GetEnvironmentVariableA("METAL_FSR4_FG",nullptr,0),"FG401 control mode conflict");
   puts("FG401_CONTROL direct_swap=1");return;
  }
  char mode[16]{};
  need(GetEnvironmentVariableA("METAL_FSR4_FG",mode,sizeof(mode))==5&&
       !strcmp(mode,"4.0.1"),"FG401 probe requires METAL_FSR4_FG=4.0.1");
  need(!GetEnvironmentVariableA("WF_CUBE_FG_BACKEND",nullptr,0),"FG401 override forbidden");
  constexpr auto dll=L"amd_fidelityfx_framegeneration_dx12.dll";
  openModule(dll);
  need(metalFgShaderCache::prepare(device),"FG401 translated shader cache");
  char captureMode[2]{};
  bool single=GetEnvironmentVariableA("WF_FG401_CAPTURE176",captureMode,sizeof(captureMode))==1&&captureMode[0]=='1';
  bool range=GetEnvironmentVariableA("WF_FG401_CAPTURE168_176",captureMode,sizeof(captureMode))==1&&captureMode[0]=='1';
  need(!(single&&range),"conflicting capture modes");
  char trial[16]{};
  const DWORD trialLength=GetEnvironmentVariableA("WF_FG401_TAIL",trial,sizeof(trial));
  if(trialLength){
   need(trialLength<sizeof(trial)&&!single&&!range&&!Visible&&::W==3440&&::H==1440,"tail test settings");
   static TailTrial test;
   test.init(device,trial,GetEnvironmentVariableA("WF_FG401_PIXELS",nullptr,0)>0);
  }else if(single||range){
   need(!Visible&&::W==3440&&::H==1440&&MaxFrames==8,"capture176 requires hidden wide cube");
   static FgCapture176 capture;
   capture.range=range;
   capture.install(device);
  }
  ffxCreateContextDescFrameGeneration desc{};
  desc.flags=FFX_FRAMEGENERATION_ENABLE_DEPTH_INVERTED;
  desc.displaySize={::W,::H};desc.maxRenderSize={RW,RH};
  desc.backBufferFormat=FFX_API_SURFACE_FORMAT_R8G8B8A8_UNORM;
  FrameGenerationBridge::init(device,desc,dll,false,true);
  readback=GetEnvironmentVariableA("WF_FG401_PIXELS",nullptr,0)>0;
  if(readback){
   rowBytes=(W*4+255u)&~255u;
   D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_READBACK;
   D3D12_RESOURCE_DESC b{};b.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
   b.Width=UINT64(rowBytes)*H;b.Height=b.DepthOrArraySize=b.MipLevels=b.SampleDesc.Count=1;
   b.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
   for(auto& buf:samples)
    check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&b,D3D12_RESOURCE_STATE_COPY_DEST,
          nullptr,IID_PPV_ARGS(buf.GetAddressOf())),"FG401 sample");
  }
 }
 static ffxReturnCode_t observe(ffxCallbackDescFrameGenerationPresent* p,void* user){
  auto& self=*static_cast<SceneFrameGeneration*>(user);
  auto list=static_cast<ID3D12GraphicsCommandList*>(p->commandList);
  auto src=static_cast<ID3D12Resource*>(p->currentBackBuffer.resource);
  auto dst=static_cast<ID3D12Resource*>(p->outputSwapChainBuffer.resource);
  if(!list||!src||!dst||p->currentUI.resource){
   ++self.callbackFailures;return FFX_API_RETURN_ERROR_PARAMETER;
  }
  if(Fg401Pace::current)Fg401Pace::current->callback(p->frameID,p->isGeneratedFrame);
  D3D12_RESOURCE_BARRIER bars[2]{};
  bars[0].Transition={src,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,state(p->currentBackBuffer.state),D3D12_RESOURCE_STATE_COPY_SOURCE};
  bars[1].Transition={dst,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,state(p->outputSwapChainBuffer.state),D3D12_RESOURCE_STATE_COPY_DEST};
  for(auto& b:bars)if(b.Transition.StateBefore!=b.Transition.StateAfter)list->ResourceBarrier(1,&b);
  list->CopyResource(dst,src);
  if(TailTrial::active&&self.readback&&p->isGeneratedFrame)
   TailTrial::active->image(list,src,p->frameID,self.rowBytes);
  int slot=-1;
  if(p->frameID==3&&!p->isGeneratedFrame)slot=0;
  if(p->frameID==4)slot=p->isGeneratedFrame?1:2;
  if(self.readback&&slot>=0){
   D3D12_TEXTURE_COPY_LOCATION to{},from{};
   from.pResource=src;from.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
   to.pResource=self.samples[slot].Get();to.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
   to.PlacedFootprint.Footprint={DXGI_FORMAT_R8G8B8A8_UNORM,self.W,self.H,1,self.rowBytes};
   list->CopyTextureRegion(&to,0,0,0,&from,nullptr);
   if(self.captured.fetch_or(1u<<slot)&(1u<<slot))++self.callbackFailures;
  }
  for(auto& b:bars){
   std::swap(b.Transition.StateBefore,b.Transition.StateAfter);
   if(b.Transition.StateBefore!=b.Transition.StateAfter)list->ResourceBarrier(1,&b);
  }
  if(p->isGeneratedFrame)++self.generatedPresents;else ++self.realCallbacks;
  return FFX_API_RETURN_OK;
 }
 void run(ID3D12GraphicsCommandList* list,ID3D12Resource* depth,ID3D12Resource* motion,
          float jx,float jy,float dt,bool reset,ID3D12Resource* =nullptr){
  if(fsrOnly)return;
  ffxDispatchDescFrameGenerationPrepareV2 p{};
  p.header.type=FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2;
  p.commandList=list;p.renderSize={RW,RH};p.jitterOffset={jx,jy};p.motionVectorScale={float(RW),float(RH)};
  p.frameTimeDelta=dt;p.reset=reset;p.cameraNear=.1f;p.cameraFar=100;p.cameraFovAngleVertical=2*atanf(1/1.8f);
  p.viewSpaceToMetersFactor=1;p.depth=ffxApiGetResourceDX12(depth);p.motionVectors=ffxApiGetResourceDX12(motion);
  p.cameraUp[1]=p.cameraRight[0]=p.cameraForward[2]=1;
  prepare(p,true,observe,this);
 }
 void verifyOutput(unsigned n,const std::wstring& base){
  if(fsrOnly){
   need(directPresents==n&&!context&&!swapContext&&!dispatchReports&&!generatedCallbacks&&!realCallbacks&&
        !generatedPresents&&!callbackFailures&&!metalFgShaderCache::replaced,"FG401 control mismatch");
   printf("FG401_DIRECT inputs=%u present_ok=%u generated=0\n",n,directPresents);return;
  }
  printf("FG401_TOTAL inputs=%u callbacks=%u real=%u generated=%u errors=%u shaders=%u captured=%u\n",
         n,dispatchReports.load(),realCallbacks.load(),generatedPresents.load(),callbackFailures.load(),
         metalFgShaderCache::replaced.load(),captured.load());
  need(activeProvider==amd401Id&&!generationOverride&&metalFgShaderCache::replaced==78,"FG401 provider or shader mismatch");
  need(dispatchReports==n&&generatedCallbacks==n&&realCallbacks==n&&generatedPresents==n&&!callbackFailures,
       "FG401 callback or output mismatch");
  if(ticks){
   for(const auto& trace:traces)
    need(trace.prepared==FgGroupList::prepareSteps&&trace.count==FgGroupList::steps,"unexpected FG401 phase boundaries");
   // The SDK's wait-for-presents has drained all command lists before this read.
   void* ptr=nullptr;check(ticks->Map(0,nullptr,&ptr),"FG401 timestamp readback");
   auto* values=static_cast<const UINT64*>(ptr);
   printf("FG401_GPU_HZ %llu\n",(unsigned long long)frequency);
   for(unsigned i=0;i<n;++i){
    auto* sample=values+stride*i;
    printf("FG401_GPU frame=%u start=%llu end=%llu\n",i,
           (unsigned long long)sample[0],(unsigned long long)sample[stride-1]);
    if(traces.empty())continue;
    for(unsigned j=0;j<FgGroupList::steps;++j){
     const auto& a=traces[i].order[j];const auto& b=traces[0].order[j];
     if(i==0)printf("FG401_STEP index=%u pso=%u grid=%u,%u,%u\n",j,a.pso,a.x,a.y,a.z);
     need(a.pso==b.pso&&a.x==b.x&&a.y==b.y&&a.z==b.z,"unstable FG401 graph");
    }
    need(traces[i].executed==FgGroupList::limit(i),"prefix dispatch count");
    printf("FG401_PREFIX frame=%u prepare=%u executed=%u\n",i,traces[i].prepared,traces[i].executed);
   }
   D3D12_RANGE empty{0,0};ticks->Unmap(0,&empty);
  }
  if(Fg401Pace::current)Fg401Pace::current->finish();
  if(TailTrial::active)TailTrial::active->finish(base);
  else if(FgCapture176::active)FgCapture176::active->save(base);
  if(!readback)return;
  need(captured==7,"missing FG401 samples");
  const wchar_t* names[]={L"prev",L"generated",L"current"};
  for(int i=0;i<3;i++){
   void* ptr=nullptr;
   check(samples[i]->Map(0,nullptr,&ptr),"FG401 readback");
   auto f=_wfopen((base+L"\\"+names[i]+L".rgba").c_str(),L"wbx");
   bool ok=f!=nullptr;
   for(unsigned y=0;ok&&y<H;y++)
    ok=fwrite(static_cast<unsigned char*>(ptr)+y*rowBytes,4,W,f)==W;
   if(f)ok=fclose(f)==0&&ok;
   D3D12_RANGE empty{0,0};samples[i]->Unmap(0,&empty);
   need(ok,"FG401 sample write");
  }
 }
};
