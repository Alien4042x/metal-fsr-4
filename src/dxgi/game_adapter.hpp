#pragma once
// WineForge-Internal: fsr4/generic-dxgi-game-fg-adapter-v1.
#include "../runtime/fsr_frame_generation_bridge.hpp"
#ifdef WF_FG402_CUBE
#include <upscalers/include/ffx_upscale.h>
#include "../../experimental/fg402/swapchain.hpp"
#else
#include "../vendor/fsr-sdk/upscalers/include/ffx_upscale.h"
#endif
#include <array>
#include <wrl/client.h>
#include <vector>
#include <algorithm>
#include <memory>
#include <atomic>
#include <string>
#include "fg_queue_observer.hpp"
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
#include "present_counters.hpp"
#endif
#ifdef WF_FG402_METALFX_LIVE
#include "../../experimental/fg402/metalfx_d3d12.hpp"
#endif
namespace wfGameFg {
thread_local bool insideSdk=false;
struct SdkScope {bool previous=insideSdk;SdkScope(){insideSdk=true;}~SdkScope(){insideSdk=previous;}};
// The game can request its own AMD swapchain after creating the factory.
// Once it does, never start a second generator on the same presentation path.
inline std::atomic<bool> gameOwnsGeneration{false};
#ifdef WF_FG_PACKED_ASSETS
inline std::atomic<bool> automaticProfileAvailable{false};
#endif
static bool requested(){
 if(gameOwnsGeneration.load())return false;
#ifdef WF_FG_PACKED_ASSETS
 if(!automaticProfileAvailable)return false;
#endif
 wchar_t value[2]{};
 return GetEnvironmentVariableW(L"Enabled_Metal_FG",value,2)==1&&value[0]==L'1'&&wfFgQueueMode::amdSelected(true);
}
class Swap;
static std::mutex registryMutex;
static std::vector<Swap*> swaps;
using CreateRtv = void (STDMETHODCALLTYPE *)(ID3D12Device*,ID3D12Resource*,const D3D12_RENDER_TARGET_VIEW_DESC*,D3D12_CPU_DESCRIPTOR_HANDLE);
struct RtvHook {void** table;CreateRtv original;bool active;};
static std::mutex rtvHookMutex;
static std::vector<RtvHook> rtvHooks;
static void STDMETHODCALLTYPE observeCreateRtv(ID3D12Device*,ID3D12Resource*,const D3D12_RENDER_TARGET_VIEW_DESC*,D3D12_CPU_DESCRIPTOR_HANDLE);
static bool installRtvHook(ID3D12Device*);
static void restoreRtvHooks();
class Swap final:public IDXGISwapChain4 {
 std::atomic<ULONG> refs{1};
public:
 std::recursive_mutex mutex;
 FrameGenerationBridge::Timing feedTiming,presentTiming;
 std::unique_ptr<FrameGenerationBridge> fgOwner=std::make_unique<FrameGenerationBridge>();
 FrameGenerationBridge& fg=*fgOwner;
 IDXGISwapChain4* inner=nullptr;
 ID3D12CommandQueue* queue=nullptr;
 ID3D12Device* device=nullptr;
 DXGI_SWAP_CHAIN_DESC1 desc{};
 UINT contextFlags=0;
 bool prepared=false,pendingPrepare=false,broken=false;
 unsigned missingHudlessReports=0;
#ifdef WF_FG402_METALFX_LIVE
 std::unique_ptr<wfMetalFxLive::D3D12> metalFx;
 std::atomic<bool> metalFxProduced{false};
 std::atomic<unsigned> metalFxCallbacks{0};
 bool metalFxGame=false,metalFxUnsupported=false;
 static bool metalFxRequested(bool& game){
  wchar_t path[MAX_PATH]{};
  const DWORD n=GetEnvironmentVariableW(L"WF_METALFX_LIVE_LIB",path,MAX_PATH);
  if(!n)return false;
  FrameGenerationBridge::need(n<MAX_PATH,"MetalFX test library path");
  game=!GetEnvironmentVariableW(L"WF_CUBE_SCHEDULE",nullptr,0);
  return true;
 }
 static ffxReturnCode_t generateMetalFx(ffxDispatchDescFrameGeneration* params,void* user){
  auto& self=*static_cast<Swap*>(user);
  try{
   const bool produced=self.metalFxProduced.exchange(false,std::memory_order_acq_rel);
   if(produced){
    FrameGenerationBridge::need(params->numGeneratedFrames==1,"MetalFX callback count");
    self.metalFx->recordOutput(*params);
    ++self.fg.generatedCallbacks;
   }else params->numGeneratedFrames=0;
   ++self.metalFxCallbacks;
   if(params->frameID<6||params->frameID%60==0)
    wfGame401::log("MFX_CALLBACK id=%llu generated=%u",
        static_cast<unsigned long long>(params->frameID),params->numGeneratedFrames);
   return FFX_API_RETURN_OK;
  }catch(const std::exception& e){
   ++self.fg.callbackFailures;
   params->numGeneratedFrames=0;
   wfGame401::log("ERROR MetalFX callback=%s",e.what());
   return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
  }
 }
 void prepareMetalFx(ffxDispatchDescFrameGenerationPrepareV2 input,bool enabled,FfxApiResource clean){
  const bool changed=fg.enabledLast!=enabled;
  if(changed)fg.drain();
  if(enabled){
   input.reset=input.reset||changed;
   metalFx->recordInputs(device,static_cast<ID3D12GraphicsCommandList*>(input.commandList),input,clean);
  }else metalFx->discardInputs();
  ffxConfigureDescFrameGeneration cfg{};
  cfg.header.type=FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
  cfg.frameGenerationEnabled=enabled;
  cfg.swapChain=fg.swap;
  cfg.frameGenerationCallback=generateMetalFx;
  cfg.frameGenerationCallbackUserContext=this;
  cfg.generationRect={0,0,int(desc.Width),int(desc.Height)};
  cfg.frameID=fg.frames;
  // The mapped upload buffer is reused only after a fence on the graphics
  // queue. The interpolation output copy must run on that same queue.
  cfg.allowAsyncWorkloads=false;
  FrameGenerationBridge::need(fg.configure(&fg.context,&cfg.header)==0,"configure MetalFX swapchain callback");
  fg.enabledLast=enabled;
  ++fg.frames;
 }
#endif
#ifdef WF_FG402_MATCHED_TEST
 wchar_t matchedOffPath[MAX_PATH]{};
 ULONGLONG matchedPollAt=0;
 bool matchedOff=false,matchedHasFsr=false;
 bool matchedBypass(){
  if(!matchedOffPath[0])return false;
  const auto now=GetTickCount64();
  if(now<matchedPollAt)return matchedOff;
  matchedPollAt=now+100;
  const DWORD attrs=GetFileAttributesW(matchedOffPath);
  const bool off=attrs!=INVALID_FILE_ATTRIBUTES && !(attrs&FILE_ATTRIBUTE_DIRECTORY);
  if(off!=matchedOff)wfGame401::log("MATCHED_FG bypass=%u",unsigned(off));
  matchedOff=off;
  return matchedOff;
 }
#endif
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
 PresentCounters counters;
#endif
 ffxDispatchDescFrameGenerationPrepareV2 pendingInput{};
 ID3D12Resource* hudlessBuffers[2]{};bool hudlessStates[2]{};unsigned hudlessCaptures=0;
 struct QueueCapture {
  Microsoft::WRL::ComPtr<ID3D12CommandAllocator> allocator;
  Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList> list;
  UINT64 completion=0;
 };
 std::array<QueueCapture,2> queueCaptures;
 Microsoft::WRL::ComPtr<ID3D12Fence> captureFence;
 UINT64 captureSerial=0;
#ifdef WF_FG401_HUD_TIMING
 Microsoft::WRL::ComPtr<ID3D12Fence> hudEnd;
 UINT64 hudMark=0;
 const char* markSubmittedHud(){
  if(!test401||!prepared||!captureSerial)return "no_prepared_frame";
  if(!hudEnd&&FAILED(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&hudEnd))))return "create_failed";
  if(FAILED(queue->Signal(hudEnd.Get(),captureSerial)))return "signal_failed";
  hudMark=captureSerial;
  return "marked";
 }
 void inspectSubmittedHud(){
  if(!hudMark)return;
  const auto mark=hudMark;
  hudMark=0;
  const auto completed=hudEnd->GetCompletedValue();
  if(!prepared||mark!=captureSerial||completed==UINT64_MAX||completed>mark){
   wfGame401::log("HUD_MARK_SKIP reason=invalid_sample");
   return;
  }
  wfGame401::log("HUD_AT_PRESENT captured=%llu pending=%u",mark,unsigned(completed<mark));
 }
#endif
 const bool amdQueueCapture=wfFgQueueMode::amdBoundaryRequested();
#ifdef WF_FG401_GAME
 const bool test401=wfGame401::requested();
 using InputMode=wfGame401::InputPacing::Mode;
 const InputMode paceInput=test401?wfGame401::inputPacingSelected():InputMode::Off;
 wfGame401::InputPacing inputPacing;
 wfGame401::Startup startup401;
 wfGame401::ResetWindow resetWindow;
 unsigned heldFrames=0;
 UINT actualWidth=0,actualHeight=0;
#endif
 void prepareGame(ffxDispatchDescFrameGenerationPrepareV2 input,bool enabled,FfxApiResource clean={}){
#ifdef WF_FG402_METALFX_LIVE
  if(metalFx){
   if(input.reset||!enabled)inputPacing.cut();
   prepareMetalFx(input,enabled,clean);
   return;
  }
#endif
#ifdef WF_FG401_GAME
  if(test401){
   if(input.reset||!enabled)inputPacing.cut();
   wfGame401::prepare(fg,input,enabled,clean);
   if(enabled)wfCamera401::prepared(queue,fg.frames-1);
   return;
  }
#endif
  fg.prepareLegacy(input,enabled,clean);
 }
 bool queueCaptureFailed=false;
 std::atomic<ID3D12Resource*> capturedScene{nullptr};
 struct RtvBinding {SIZE_T handle;ID3D12Resource* resource;};
 std::vector<RtvBinding> backbufferRtvs;
 void noteRtv(D3D12_CPU_DESCRIPTOR_HANDLE handle,ID3D12Resource* resource){
  std::lock_guard<std::recursive_mutex> l(mutex);
  backbufferRtvs.erase(std::remove_if(backbufferRtvs.begin(),backbufferRtvs.end(),[&](const RtvBinding& b){return b.handle==handle.ptr;}),backbufferRtvs.end());
  if(!resource)return;
  const auto d=resource->GetDesc();
  if(d.Dimension!=D3D12_RESOURCE_DIMENSION_TEXTURE2D||d.Width!=desc.Width||d.Height!=desc.Height||d.Format!=desc.Format)return;
  for(UINT i=0;i<desc.BufferCount;++i){ID3D12Resource* candidate=nullptr;
   if(SUCCEEDED(inner->GetBuffer(i,IID_PPV_ARGS(&candidate)))){const bool match=candidate==resource;candidate->Release();if(match){backbufferRtvs.push_back({handle.ptr,resource});return;}}
  }
 }
 ID3D12Resource* resourceForRtv(D3D12_CPU_DESCRIPTOR_HANDLE handle) const {
  for(const auto& b:backbufferRtvs)if(b.handle==handle.ptr)return b.resource;
  return nullptr;
 }
 void clearPending(){
  if(!pendingPrepare)return;
  if(pendingInput.commandList)static_cast<IUnknown*>(pendingInput.commandList)->Release();
  if(pendingInput.depth.resource)static_cast<IUnknown*>(pendingInput.depth.resource)->Release();
  if(pendingInput.motionVectors.resource)static_cast<IUnknown*>(pendingInput.motionVectors.resource)->Release();
  pendingInput={};pendingPrepare=false;
 }
 void holdPending(const ffxDispatchDescFrameGenerationPrepareV2& input){
  pendingInput=input;
  static_cast<IUnknown*>(pendingInput.commandList)->AddRef();
  static_cast<IUnknown*>(pendingInput.depth.resource)->AddRef();
  static_cast<IUnknown*>(pendingInput.motionVectors.resource)->AddRef();
  pendingPrepare=true;
 }
 static bool captureRequested(){char v[2]{};return GetEnvironmentVariableA("METAL_FG_CAPTURE_HUDLESS",v,2)==1&&v[0]=='1';}
 void releaseHudless(){for(auto& r:hudlessBuffers)if(r){r->Release();r=nullptr;}hudlessStates[0]=hudlessStates[1]=false;}
 // Exact current backbuffer identity is required; size alone is insufficient.
 bool captureBeforeUi(ID3D12GraphicsCommandList* list,ID3D12Resource* color,D3D12_RESOURCE_STATES before,
                      const char* boundary="upscale_list_close"){
  std::lock_guard<std::recursive_mutex> l(mutex);SdkScope scope;
  if(!captureRequested()||!pendingPrepare||queueCaptureFailed)return false;
  ID3D12Resource* back=nullptr;if(FAILED(inner->GetBuffer(inner->GetCurrentBackBufferIndex(),IID_PPV_ARGS(&back))))return false;
  const bool match=back==color;back->Release();if(!match)return false;
  // AMD Resource Lifetime: async HUDLess input must be double buffered.
  const unsigned slot=fg.frames%2;auto& hudless=hudlessBuffers[slot];auto& hudlessReadable=hudlessStates[slot];
  if(!hudless){auto d=color->GetDesc();d.Flags=D3D12_RESOURCE_FLAG_NONE;D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_DEFAULT;FrameGenerationBridge::check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&d,D3D12_RESOURCE_STATE_COPY_DEST,nullptr,IID_PPV_ARGS(&hudless)),"HUD-less capture texture");}
  auto transition=[&](ID3D12Resource* r,D3D12_RESOURCE_STATES a,D3D12_RESOURCE_STATES b){if(a==b)return;D3D12_RESOURCE_BARRIER bar{};bar.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;bar.Transition={r,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,a,b};list->ResourceBarrier(1,&bar);};
  transition(color,before,D3D12_RESOURCE_STATE_COPY_SOURCE);
  if(hudlessReadable)transition(hudless,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,D3D12_RESOURCE_STATE_COPY_DEST);
  list->CopyResource(hudless,color);
  transition(hudless,D3D12_RESOURCE_STATE_COPY_DEST,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);hudlessReadable=true;
  transition(color,D3D12_RESOURCE_STATE_COPY_SOURCE,before);
  try {
   // The HUD boundary may belong to a later recording. Prepare on the same
   // list as the clean scene copy so it sees the completed HUD-less texture.
   auto prepare=pendingInput;prepare.commandList=list;
   prepareGame(prepare,true,ffxApiGetResourceDX12(hudless,FFX_API_RESOURCE_STATE_COMPUTE_READ));
   capturedScene.store(hudless,std::memory_order_release);
   prepared=true;clearPending();
#ifdef WF_FG402_INLINE_EARLY
   if(test401 && wfGame401::earlySelected() && !wfHudTrace::edgeCopyRecording){
    wfHudTrace::noteInline(this,list,color);
    if(hudlessCaptures<4 || (hudlessCaptures+1)%120==0)
     wfGame401::log("INLINE_CAPTURE id=%llu source=%s",fg.frames-1,boundary);
   }
#endif
  }catch(...){clearPending();throw;}
  if(++hudlessCaptures<=4||hudlessCaptures%128==0)fprintf(stderr,"FG_HUDLESS_CAPTURE count=%u source=current_backbuffer boundary=%s buffers=2 slot=%u width=%u height=%u\n",hudlessCaptures,boundary,slot,desc.Width,desc.Height);
  return true;
 }

 const char* captureAtQueueBoundary(const wfHudTrace::EdgePlan& plan){
  const bool amd=amdQueueCapture&&
      (fg.activeProvider==fg.legacyProvider || (fg.requireAmdMl&&fg.activeProvider==fg.amdMlId));
  if(!amd||!pendingPrepare||broken||queueCaptureFailed)return "capture_not_pending";
  auto& slot=queueCaptures[fg.frames%queueCaptures.size()];
  if(slot.completion){
   const auto completed=captureFence->GetCompletedValue();
   if(completed==UINT64_MAX){queueCaptureFailed=true;return "device_removed";}
   if(completed<slot.completion)return "capture_allocator_busy";
  }
  try{
   const auto node=queue->GetDesc().NodeMask;
   if(!captureFence)FrameGenerationBridge::check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,
                                                                   IID_PPV_ARGS(&captureFence)),"HUD queue fence");
   if(!slot.list){
    FrameGenerationBridge::check(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,
                                 IID_PPV_ARGS(&slot.allocator)),"HUD queue allocator");
    FrameGenerationBridge::check(device->CreateCommandList(node,D3D12_COMMAND_LIST_TYPE_DIRECT,
                                 slot.allocator.Get(),nullptr,IID_PPV_ARGS(&slot.list)),"HUD queue list");
   }else{
    FrameGenerationBridge::check(slot.allocator->Reset(),"HUD queue allocator reset");
    FrameGenerationBridge::check(slot.list->Reset(slot.allocator.Get(),nullptr),"HUD queue list reset");
   }
   const bool captured=captureBeforeUi(slot.list.Get(),plan.target.Get(),plan.before,"next_queue_list");
   FrameGenerationBridge::check(slot.list->Close(),"HUD queue list close");
   if(!captured)return "capture_target_changed";
   ID3D12CommandList* copy=slot.list.Get();
   wfFgQueue::queueOriginal(queue,1,&copy);
   slot.completion=++captureSerial;
   FrameGenerationBridge::check(queue->Signal(captureFence.Get(),slot.completion),"HUD queue signal");
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
   counters.copiedAtQueue();
#endif
   return "prepared_amd";
  }catch(const std::exception& e){
#ifdef WF_FG401_GAME
   if(test401)wfGame401::log("ERROR capture=%s",e.what());
#endif
   fprintf(stderr,"FG_HUDLESS_CAPTURE_ERROR boundary=next_queue_list reason=%s\n",e.what());
   queueCaptureFailed=true;prepared=false;
   capturedScene.store(nullptr,std::memory_order_release);
   clearPending();
   return "queue_capture_failed";
  }
 }

 DXGI_COLOR_SPACE_TYPE colorSpace=DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
 Swap(ID3D12CommandQueue* q):queue(q){
  FrameGenerationBridge::check(queue->GetDevice(IID_PPV_ARGS(&device)),"FG game device");queue->AddRef();
#ifdef WF_FG402_MATCHED_TEST
  const auto length=GetEnvironmentVariableW(L"METAL_FG_MATCHED_OFF_PATH",matchedOffPath,MAX_PATH);
  if(length<4 || length>=MAX_PATH || matchedOffPath[1]!=L':' || matchedOffPath[2]!=L'\\')
   matchedOffPath[0]=0;
#endif
 }
 void idle(){
  ID3D12Fence* fence=nullptr;FrameGenerationBridge::check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"FG idle fence");
  HANDLE event=CreateEventW(nullptr,FALSE,FALSE,nullptr);
  if(!event){fence->Release();throw std::runtime_error("FG idle event");}
  HRESULT hr=queue->Signal(fence,1);if(SUCCEEDED(hr))hr=fence->SetEventOnCompletion(1,event);
  DWORD wait=SUCCEEDED(hr)?WaitForSingleObject(event,10000):WAIT_FAILED;
  CloseHandle(event);fence->Release();FrameGenerationBridge::need(wait==WAIT_OBJECT_0,"FG game queue idle");
 }
 void disable(){
  wfHudTrace::endRuntimeFrame(this);
  clearPending();
  if(fg.context&&fg.enabledLast){
   ffxDispatchDescFrameGenerationPrepareV2 empty{};
   // The enabled -> disabled transition drains the SDK's presentation queue.
   prepareGame(empty,false);
#ifdef WF_FG401_ASYNC
   if(test401 && startup401.state)startup401.state->cancelEarly();
#endif
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
   if(test401)startup401.retire();
#endif
  }
  prepared=false;
 }
 void resetContext(){
#ifdef WF_FG401_GAME
  resetWindow={};heldFrames=0;
#endif
  capturedScene.store(nullptr,std::memory_order_release);
  disable();fg.drain();idle();releaseHudless();
#if defined(WF_FG401_GAME) && defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
  // The graph and UI textures belong to the initial display. Keep the
  // drained provider disabled until the swapchain matches it again.
  if(test401){actualWidth=actualHeight=0;return;}
#endif
#ifdef WF_FG402_METALFX_LIVE
  // This route always uses the same fixed-size SDK context. Its feed rejects
  // other extents until the game returns to the supported mode.
  if(metalFx){metalFx->discardInputs();return;}
#endif
  if(fg.context){
   FrameGenerationBridge::need(fg.destroy(&fg.context,nullptr)==0,"FG game context destroy");
   fg.context=nullptr;
  }
  fg.enabledLast=false;
 }
 void resized(){
  DXGI_SWAP_CHAIN_DESC1 current{};
  if(FAILED(inner->GetDesc1(&current)))current={};
  desc=current;
  fg.W=desc.Width;fg.H=desc.Height;
#if defined(WF_FG401_GAME) && defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
  if(test401&&!wfGame401::extent::matches(startup401.profile,desc))
   wfGame401::log("RESIZE action=original output=%ux%u format=%u",desc.Width,desc.Height,UINT(desc.Format));
#endif
 }
 ~Swap(){
#ifdef WF_FG401_GAME
  startup401.finish();
  if(test401&&startup401.state)wfCamera401::stop(queue);
#endif
  SdkScope scope;
  try {
   std::lock_guard<std::recursive_mutex> l(mutex);
   wfHudTrace::endRuntimeFrame(this);
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
   if(test401&&startup401.state){
    try {fg.drain();}catch(...){startup401.retire(true);throw;}
#ifdef WF_FG402_REFERENCE
    startup401.state->referenceGpu.verifyDrained();
#endif
    startup401.retire(true);
    FrameGenerationBridge::need(!startup401.state->worker.failed(),"async teardown");
   }
#endif
   idle();fg.close();releaseHudless();
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
   if(test401&&startup401.state){
    auto* session=startup401.state;
#ifdef WF_FG401_ASYNC
    session->cancelEarly();
    if(wfGame401::earlySelected())
     wfGame401::log("EARLY_TOTAL recorded=%u submitted=%u",session->early.recorded,session->early.submitted);
#endif
    wfGame401::live.compare_exchange_strong(session,nullptr);
   }
#endif
#if defined(WF_FG401_GAME) && defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
   startup401.release();
#endif
  }catch(const std::exception& e){
   fprintf(stderr,"FG_GAME_QUARANTINE cleanup=%s resources_retained_until_process_exit=1\n",e.what());
   (void)fgOwner.release();
#ifdef WF_FG402_METALFX_LIVE
   (void)metalFx.release();
#endif
   for(auto& copy:queueCaptures){copy.list.Detach();copy.allocator.Detach();}
   captureFence.Detach();inner=nullptr;device=nullptr;queue=nullptr;
  }
  if(inner)inner->Release();if(device)device->Release();if(queue)queue->Release();
 }
 HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid,void** result) override {
  if(!result)return E_POINTER;*result=nullptr;
  if(iid==__uuidof(IUnknown)||iid==__uuidof(IDXGIObject)||iid==__uuidof(IDXGIDeviceSubObject)||iid==__uuidof(IDXGISwapChain)||iid==__uuidof(IDXGISwapChain1)||iid==__uuidof(IDXGISwapChain2)||iid==__uuidof(IDXGISwapChain3)||iid==__uuidof(IDXGISwapChain4)){*result=static_cast<IDXGISwapChain4*>(this);AddRef();return S_OK;}
  return E_NOINTERFACE;
 }
 ULONG STDMETHODCALLTYPE AddRef() override {return ++refs;}
 bool tryAddRef(){
  auto count=refs.load();
  while(count&&!refs.compare_exchange_weak(count,count+1)){}
  return count!=0;
 }
 ULONG STDMETHODCALLTYPE Release() override {ULONG count=--refs;if(!count){{std::lock_guard<std::mutex> l(registryMutex);swaps.erase(std::remove(swaps.begin(),swaps.end(),this),swaps.end());if(swaps.empty())restoreRtvHooks();}delete this;}return count;}
 bool feed(const ffxDispatchDescUpscale& in,UINT flags,bool gameUpscale){
  auto begin=FrameGenerationBridge::Timing::enabled()?FrameGenerationBridge::Timing::now():0;
  std::lock_guard<std::recursive_mutex> l(mutex);SdkScope scope;
  FrameGenerationBridge::TimingScope timing(feedTiming,fg,"game_feed",begin);
  if(broken||!requested()||colorSpace!=DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709||in.header.pNext||!in.depth.resource||!in.motionVectors.resource||!in.commandList||!in.renderSize.width||!in.renderSize.height||in.renderSize.width>desc.Width||in.renderSize.height>desc.Height){disable();return false;}
#ifdef WF_FG402_MATCHED_TEST
  if(test401 && matchedOffPath[0]){
   matchedHasFsr=true;
   if(matchedBypass()){
    actualWidth=in.renderSize.width;
    actualHeight=in.renderSize.height;
    disable();
    return false;
   }
  }
#endif
  if(prepared||pendingPrepare){disable();fprintf(stderr,"FG_GAME_FALLBACK reason=multiple_upscales_before_present\n");return false;}
  UINT mapped=flags&(FFX_UPSCALE_ENABLE_DISPLAY_RESOLUTION_MOTION_VECTORS|FFX_UPSCALE_ENABLE_MOTION_VECTORS_JITTER_CANCELLATION|FFX_UPSCALE_ENABLE_DEPTH_INVERTED|FFX_UPSCALE_ENABLE_DEPTH_INFINITE);
#ifdef WF_FG402_METALFX_LIVE
  if(metalFxGame){
   if(!wfMetalFxLive::D3D12::supportsGameFrame(desc,in,mapped)){
    if(!metalFxUnsupported)
     wfGame401::log("MFX_INPUT bypass=1 render=%ux%u display=%ux%u flags=%u dt_ms=%g",
                    in.renderSize.width,in.renderSize.height,desc.Width,desc.Height,mapped,in.frameTimeDelta);
    metalFxUnsupported=true;
    disable();
    return false;
   }
   if(metalFxUnsupported)wfGame401::log("MFX_INPUT bypass=0 render=%ux%u",in.renderSize.width,in.renderSize.height);
   metalFxUnsupported=false;
  }
#endif
  // FG 4.0.1 reuses its maximum extent and drains on a profile change.
  // The legacy context follows the actual render size in either direction.
#ifdef WF_FG401_GAME
  bool sizeChanged=false;
  if(test401){
   sizeChanged=in.renderSize.width!=actualWidth || in.renderSize.height!=actualHeight;
   actualWidth=in.renderSize.width;actualHeight=in.renderSize.height;
   if(!amdQueueCapture || !wfGame401::compatible(desc,in,mapped,flags&FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION)){
    disable();return false;
   }
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
   // Check before activation too. A resize may complete while the provider
   // for the original display is still warming up on its own thread.
   if(!wfGame401::extent::matches(startup401.profile,desc)){disable();return false;}
   for(auto* resource:{in.depth.resource,in.motionVectors.resource}){
    const auto d=static_cast<ID3D12Resource*>(resource)->GetDesc();
    if(d.Dimension!=D3D12_RESOURCE_DIMENSION_TEXTURE2D || d.DepthOrArraySize!=1 ||
       d.SampleDesc.Count!=1 || d.Width<actualWidth || d.Height<actualHeight){
     disable();return false;
    }
   }
#endif
#ifdef WF_FG401_CUBE_TIMING
   if(!wfGame401::bench::feed(queue)){disable();return false;}
#endif
   if(fg.context&&(mapped!=contextFlags || actualWidth>fg.maxRenderW || actualHeight>fg.maxRenderH)){
    disable();return false;
   }
   // The upscaler has already run. Bypass only interpolation, before
   // scheduling any HUD-less copy. disable() drains on the transition,
   // and the next enabled prepare resets both SDK history and generation.
   bool cut=in.reset;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
   // Consecutive viewport changes have no stable pair to interpolate.
   cut|=sizeChanged&&fg.context;
#endif
   if(resetWindow.originalOnly(cut)){
    capturedScene.store(nullptr,std::memory_order_release);
    disable();
    if(++heldFrames==1 || heldFrames%120==0)
     wfGame401::log("HISTORY action=original held=%u reset=%u fov=%g generated=%u",
        heldFrames,unsigned(in.reset),in.cameraFovAngleVertical,fg.generatedCallbacks.load());
    return false;
   }
   if(heldFrames){
    wfGame401::log("HISTORY action=resume held=%u fov=%g generated=%u",
       heldFrames,in.cameraFovAngleVertical,fg.generatedCallbacks.load());
    heldFrames=0;
   }
   if((sizeChanged||in.reset) && fg.context){
    fg.drain();
    startup401.retire();
   }
  }else
#endif
  if(fg.context&&(mapped!=contextFlags||in.renderSize.width!=fg.maxRenderW||in.renderSize.height!=fg.maxRenderH))resetContext();
  if(!fg.context){ffxCreateContextDescFrameGeneration options{};options.displaySize={desc.Width,desc.Height};options.maxRenderSize=in.renderSize;options.backBufferFormat=ffxApiGetSurfaceFormatDX12(desc.Format);options.flags=mapped;
#ifdef WF_FG401_GAME
   if(test401){
    if(!startup401.activate(fg,mapped))return false;
   }
   else
#endif
   fg.init(device,options,L"amd_fidelityfx_framegeneration_dx12.dll",true);
   contextFlags=mapped;
#ifdef WF_FG401_GAME
   if(!test401)
#endif
   fprintf(stderr,"FG_GAME_CONTEXT output=%ux%u render=%ux%u flags=%u provider=3.1.6 generation=amd input=legacy_no_world_camera\n",desc.Width,desc.Height,in.renderSize.width,in.renderSize.height,mapped);
  }
  ffxDispatchDescFrameGenerationPrepareV2 input{};
  input.commandList=in.commandList;input.renderSize=in.renderSize;input.jitterOffset=in.jitterOffset;input.motionVectorScale=in.motionVectorScale;input.frameTimeDelta=in.frameTimeDelta;input.reset=in.reset;input.cameraNear=in.cameraNear;input.cameraFar=in.cameraFar;input.cameraFovAngleVertical=in.cameraFovAngleVertical;input.viewSpaceToMetersFactor=in.viewSpaceToMetersFactor;input.depth=in.depth;input.motionVectors=in.motionVectors;
#ifdef WF_FG401_GAME
  if(test401&&sizeChanged)input.reset=true;
  if(test401
#ifdef WF_FG402_METALFX_LIVE
      && !metalFx
#endif
      && !wfCamera401::handoff(queue,fg.frames,input)){
   // Never submit a guessed or stale view. The upscaler has already run.
   capturedScene.store(nullptr,std::memory_order_release);
   disable();
   return false;
  }
#endif
  capturedScene.store(nullptr,std::memory_order_release);
  // The AMD legacy callback also needs the scene-only backbuffer. Without
  // HUDLessColor it interpolates the finished UI along with the 3D scene.
  // Defer preparation until the observed pre-UI boundary; if that boundary
  // does not occur, present the real frame without generation.
  if(captureRequested()){
   holdPending(input);
  }else{
   prepareGame(input,true);
   prepared=true;
  }
  if(wfHudTrace::installed.load(std::memory_order_acquire)){
   SIZE_T handles[16]{};
   size_t count=0;
   Microsoft::WRL::ComPtr<ID3D12Resource> backbuffer;
   if(SUCCEEDED(inner->GetBuffer(inner->GetCurrentBackBufferIndex(),IID_PPV_ARGS(&backbuffer))))
    for(const auto& binding:backbufferRtvs)if(binding.resource==backbuffer.Get()&&count<std::size(handles))
     handles[count++]=binding.handle;
   wfHudTrace::handoff(this,queue,in.commandList,backbuffer.Get(),desc.Width,desc.Height,handles,count,
                       static_cast<ID3D12Resource*>(in.depth.resource),static_cast<ID3D12Resource*>(in.motionVectors.resource),
                       gameUpscale);
  }
  return true;
 }
 HRESULT present(UINT interval,UINT flags,const DXGI_PRESENT_PARAMETERS* params){
  auto begin=!(flags&DXGI_PRESENT_TEST)&&FrameGenerationBridge::Timing::enabled()?FrameGenerationBridge::Timing::now():0;
  std::unique_lock<std::recursive_mutex> l(mutex);SdkScope scope;
  if(flags&DXGI_PRESENT_TEST)return params?inner->Present1(interval,flags,params):inner->Present(interval,flags);
#ifdef WF_FG401_HUD_TIMING
  inspectSubmittedHud();
#endif
  FrameGenerationBridge::TimingScope timing(presentTiming,fg,params?"game_present1":"game_present",begin);
  try {
#ifdef WF_FG401_ASYNC
   if(broken)return DXGI_ERROR_DEVICE_RESET;
   auto* early=test401 && startup401.state && startup401.state->early.registered ? &startup401.state->early : nullptr;
   const auto atPresent=early?wfGame401::inputUs():0;
#endif
   wfHudTrace::endRuntimeFrame(this);
#ifdef WF_FG401_GAME
    if(test401)wfCamera401::endFrame(queue);
#endif
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
   const bool missed=pendingPrepare,captured=prepared&&capturedScene.load(std::memory_order_acquire)!=nullptr;
#endif
   if(pendingPrepare){if(++missingHudlessReports<=4||missingHudlessReports%120==0)fprintf(stderr,"FG_GAME_FALLBACK reason=missing_hudless_capture count=%u\n",missingHudlessReports);clearPending();}
#ifdef WF_FG401_CUBE_TIMING
   const auto beforePresent=wfGame401::bench::us();
#endif
#ifdef WF_FG402_METALFX_LIVE
   bool fxReady=false;
   unsigned fxCallbacksBefore=0;
   if(metalFxGame&&prepared&&((flags&DXGI_PRESENT_DO_NOT_WAIT)||
      (params&&(params->DirtyRectsCount||params->pScrollRect||params->pScrollOffset))))disable();
   if(metalFx&&prepared){
    FrameGenerationBridge::need((metalFxGame||!params)&&!(flags&DXGI_PRESENT_DO_NOT_WAIT),"MetalFX Present contract");
    Microsoft::WRL::ComPtr<ID3D12Resource> hud;
    FrameGenerationBridge::check(inner->GetBuffer(inner->GetCurrentBackBufferIndex(),IID_PPV_ARGS(&hud)),
                                 "MetalFX current composited frame");
    fxReady=metalFx->produce(queue,hud.Get());
    metalFxProduced.store(fxReady,std::memory_order_release);
    fxCallbacksBefore=metalFxCallbacks.load(std::memory_order_acquire);
   }
   const bool fxScheduled=metalFx&&prepared;
#endif
#ifdef WF_FG401_GAME
   const bool pacedPair=prepared && !heldFrames && !(flags&DXGI_PRESENT_DO_NOT_WAIT)
#ifdef WF_FG402_METALFX_LIVE
                           && (!metalFx||fxReady)
#endif
                           ;
#endif
   if(!prepared)disable();auto hr=params?inner->Present1(interval,flags,params):fg.presentFrame(interval,flags);prepared=false;timing.error=FAILED(hr);
#ifdef WF_FG402_METALFX_LIVE
   if(fxScheduled){
    const unsigned callbacks=metalFxCallbacks.load(std::memory_order_acquire)-fxCallbacksBefore;
    FrameGenerationBridge::need(callbacks<=1 && (!fxReady||callbacks==1) &&
       !metalFxProduced.load(std::memory_order_acquire) && fg.callbackFailures.load()==0,
       "MetalFX callback did not consume the output inside Present");
   }
#endif
#ifdef WF_FG401_ASYNC
   if(early){
    if(hr==DXGI_ERROR_WAS_STILL_DRAWING && (flags&DXGI_PRESENT_DO_NOT_WAIT) && early->registered){
     prepared=true; // No SDK submission. A retry owns the original recording.
     return hr;
    }
    FrameGenerationBridge::need(!early->registered && early->id==fg.frames-1,"unsubmitted early list");
    if(early->submitted<=4 || fg.frames%60==0)
     wfGame401::log("EARLY_FG id=%llu recorded=%u submitted=%u record_us=%lld lead_us=%lld",
         early->id,early->recorded,early->submitted,(long long)(early->end-early->start),(long long)(atPresent-early->end));
   }
#endif
#ifdef WF_FG401_CUBE_TIMING
   if(test401)wfGame401::log("BENCH_PRESENT mode=%u tid=%lu begin=%llu end=%llu",
       wfGame401::bench::mode.load(),GetCurrentThreadId(),beforePresent,wfGame401::bench::us());
#endif
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
   const char* mode=!fg.context?"idle":fg.activeProvider==fg.legacyProvider?"amd316":fg.requireAmdMl?fg.mlMode:"other";
   UINT renderWidth=fg.maxRenderW,renderHeight=fg.maxRenderH;
#ifdef WF_FG401_GAME
   if(test401){renderWidth=actualWidth;renderHeight=actualHeight;}
   if(test401&&heldFrames)mode="original401";
#endif
#ifdef WF_FG402_METALFX_LIVE
   if(metalFx)mode="metalfx";
#endif
#ifdef WF_FG402_MATCHED_TEST
   if(test401 && matchedOffPath[0]){
    // Keep an already prepared frame on its original route. When the game
    // has switched to SGSR this adapter sees no upscaler descriptor.
    if(!matchedHasFsr && !pacedPair)matchedBypass();
    if(matchedOff){
     mode=matchedHasFsr?"compare_fsr":"compare_other";
     if(!matchedHasFsr)renderWidth=renderHeight=0;
    }
    matchedHasFsr=false;
   }
#endif
   counters.sample(inner,hr,mode,desc.Width,desc.Height,renderWidth,renderHeight,
                   fg.generatedCallbacks.load(),fg.callbackFailures.load(),hudlessCaptures,missingHudlessReports);
   if(wfHudTrace::installed.load(std::memory_order_acquire))wfHudTrace::present(this,missed,captured,hr,fg.generatedCallbacks.load(),fg.callbackFailures.load());
#endif
#ifdef WF_FG401_GAME
   if(paceInput!=InputMode::Off){
    wfGame401::MetalHandoff handoff;
#ifdef WF_FG401_ASYNC
    if(paceInput==InputMode::Overlap && hr==S_OK && pacedPair && fg.frames && startup401.state){
#ifdef WF_FG402_REFERENCE
     handoff=startup401.state->referenceGpu.handoff(fg.frames-1);
#endif
     if(!handoff.value)
     handoff=startup401.state->worker.handoff(fg.frames-1);
    }
#endif
    const auto policy=paceInput==InputMode::Overlap && !handoff.value?InputMode::Cadence:paceInput;
    auto plan=inputPacing.submit(wfGame401::inputUs(),fg.generatedCallbacks.load(),hr==S_OK,pacedPair,policy);
    if(plan.limit>plan.start){
     const auto id=inputPacing.submitted;
     Microsoft::WRL::ComPtr<IDXGISwapChain4> chain=inner;
     timing.finish(); // Update shared timing under the swap lock, before the separate pacing wait.
     l.unlock();
     wfGame401::waitForInput(chain.Get(),plan,id,handoff);
    }
   }
#endif
   return hr;}catch(const std::exception& e){
    if(!l.owns_lock())l.lock();
#ifdef WF_FG401_GAME
    if(test401)wfGame401::log("ERROR present=%s",e.what());
#endif
    timing.error=true;fprintf(stderr,"FG_GAME_FATAL present=%s\n",e.what());broken=true;return DXGI_ERROR_DEVICE_RESET;}
 }
 HRESULT STDMETHODCALLTYPE SetPrivateData(REFGUID guid, UINT data_size, const void *data) override {return inner->SetPrivateData(guid, data_size, data);}
 HRESULT STDMETHODCALLTYPE SetPrivateDataInterface(REFGUID guid, const IUnknown *object) override {return inner->SetPrivateDataInterface(guid, object);}
 HRESULT STDMETHODCALLTYPE GetPrivateData(REFGUID guid, UINT *data_size, void *data) override {return inner->GetPrivateData(guid, data_size, data);}
 HRESULT STDMETHODCALLTYPE GetParent(REFIID riid, void **parent) override {return inner->GetParent(riid, parent);}
 HRESULT STDMETHODCALLTYPE GetDevice(REFIID riid, void **device) override {return inner->GetDevice(riid, device);}
 HRESULT STDMETHODCALLTYPE Present(UINT sync_interval, UINT flags) override {return present(sync_interval,flags,nullptr);}
 HRESULT STDMETHODCALLTYPE GetBuffer(UINT buffer_idx, REFIID riid, void **surface) override {return inner->GetBuffer(buffer_idx, riid, surface);}
 HRESULT STDMETHODCALLTYPE SetFullscreenState(WINBOOL fullscreen, IDXGIOutput *target) override {return inner->SetFullscreenState(fullscreen, target);}
 HRESULT STDMETHODCALLTYPE GetFullscreenState(WINBOOL *fullscreen, IDXGIOutput **target) override {return inner->GetFullscreenState(fullscreen, target);}
 HRESULT STDMETHODCALLTYPE GetDesc(DXGI_SWAP_CHAIN_DESC *desc) override {return inner->GetDesc(desc);}
 HRESULT STDMETHODCALLTYPE ResizeBuffers(UINT buffer_count, UINT width, UINT height, DXGI_FORMAT format, UINT flags) override {std::lock_guard<std::recursive_mutex> l(mutex);SdkScope scope;try{
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
  if(wfHudTrace::edgeActive())wfHudTrace::invalidate(this);
#endif
  resetContext();backbufferRtvs.clear();auto hr=inner->ResizeBuffers(buffer_count, width, height, format, flags);if(SUCCEEDED(hr))resized();return hr;}catch(...){broken=true;return DXGI_ERROR_DEVICE_RESET;}}
 HRESULT STDMETHODCALLTYPE ResizeTarget(const DXGI_MODE_DESC *target_mode_desc) override {DXGI_MODE_DESC modeFixed{};const DXGI_MODE_DESC* modeUse=target_mode_desc;if(target_mode_desc&&target_mode_desc->RefreshRate.Numerator&&target_mode_desc->RefreshRate.Numerator<=30u*target_mode_desc->RefreshRate.Denominator){modeFixed=*target_mode_desc;modeFixed.RefreshRate.Numerator=0;modeFixed.RefreshRate.Denominator=0;modeUse=&modeFixed;fprintf(stderr,"FG_REFRESH_CLAMP from=%u/%u to=auto (ResizeTarget)\n",target_mode_desc->RefreshRate.Numerator,target_mode_desc->RefreshRate.Denominator);}return inner->ResizeTarget(modeUse);}
 HRESULT STDMETHODCALLTYPE GetContainingOutput(IDXGIOutput **output) override {return inner->GetContainingOutput(output);}
 HRESULT STDMETHODCALLTYPE GetFrameStatistics(DXGI_FRAME_STATISTICS *stats) override {return inner->GetFrameStatistics(stats);}
 HRESULT STDMETHODCALLTYPE GetLastPresentCount(UINT *last_present_count) override {return inner->GetLastPresentCount(last_present_count);}
 HRESULT STDMETHODCALLTYPE GetDesc1(DXGI_SWAP_CHAIN_DESC1 *pDesc) override {return inner->GetDesc1(pDesc);}
 HRESULT STDMETHODCALLTYPE GetFullscreenDesc(DXGI_SWAP_CHAIN_FULLSCREEN_DESC *pDesc) override {return inner->GetFullscreenDesc(pDesc);}
 HRESULT STDMETHODCALLTYPE GetHwnd(HWND *pHwnd) override {return inner->GetHwnd(pHwnd);}
 HRESULT STDMETHODCALLTYPE GetCoreWindow(REFIID refiid, void **ppUnk) override {return inner->GetCoreWindow(refiid, ppUnk);}
 HRESULT STDMETHODCALLTYPE Present1(UINT SyncInterval, UINT PresentFlags, const DXGI_PRESENT_PARAMETERS *pPresentParameters) override {return present(SyncInterval,PresentFlags,pPresentParameters);}
 WINBOOL STDMETHODCALLTYPE IsTemporaryMonoSupported() override {return inner->IsTemporaryMonoSupported();}
 HRESULT STDMETHODCALLTYPE GetRestrictToOutput(IDXGIOutput **ppRestrictToOutput) override {return inner->GetRestrictToOutput(ppRestrictToOutput);}
 HRESULT STDMETHODCALLTYPE SetBackgroundColor(const DXGI_RGBA *pColor) override {return inner->SetBackgroundColor(pColor);}
 HRESULT STDMETHODCALLTYPE GetBackgroundColor(DXGI_RGBA *pColor) override {return inner->GetBackgroundColor(pColor);}
 HRESULT STDMETHODCALLTYPE SetRotation(DXGI_MODE_ROTATION Rotation) override {return inner->SetRotation(Rotation);}
 HRESULT STDMETHODCALLTYPE GetRotation(DXGI_MODE_ROTATION *pRotation) override {return inner->GetRotation(pRotation);}
 HRESULT STDMETHODCALLTYPE SetSourceSize(UINT width, UINT height) override {return inner->SetSourceSize(width, height);}
 HRESULT STDMETHODCALLTYPE GetSourceSize(UINT *width, UINT *height) override {return inner->GetSourceSize(width, height);}
 HRESULT STDMETHODCALLTYPE SetMaximumFrameLatency(UINT max_latency) override {return inner->SetMaximumFrameLatency(max_latency);}
 HRESULT STDMETHODCALLTYPE GetMaximumFrameLatency(UINT *max_latency) override {return inner->GetMaximumFrameLatency(max_latency);}
 HANDLE STDMETHODCALLTYPE GetFrameLatencyWaitableObject() override {return inner->GetFrameLatencyWaitableObject();}
 HRESULT STDMETHODCALLTYPE SetMatrixTransform(const DXGI_MATRIX_3X2_F *matrix) override {return inner->SetMatrixTransform(matrix);}
 HRESULT STDMETHODCALLTYPE GetMatrixTransform(DXGI_MATRIX_3X2_F *matrix) override {return inner->GetMatrixTransform(matrix);}
 UINT STDMETHODCALLTYPE GetCurrentBackBufferIndex() override {return inner->GetCurrentBackBufferIndex();}
 HRESULT STDMETHODCALLTYPE CheckColorSpaceSupport(DXGI_COLOR_SPACE_TYPE colour_space, UINT *colour_space_support) override {return inner->CheckColorSpaceSupport(colour_space, colour_space_support);}
 HRESULT STDMETHODCALLTYPE SetColorSpace1(DXGI_COLOR_SPACE_TYPE colour_space) override {std::lock_guard<std::recursive_mutex> l(mutex);try{disable();auto hr=inner->SetColorSpace1(colour_space);if(SUCCEEDED(hr))colorSpace=colour_space;return hr;}catch(...){return DXGI_ERROR_DEVICE_RESET;}}
 HRESULT STDMETHODCALLTYPE ResizeBuffers1(UINT buffer_count, UINT width, UINT height, DXGI_FORMAT format, UINT flags, const UINT *node_mask, IUnknown *const *present_queue) override {std::lock_guard<std::recursive_mutex> l(mutex);SdkScope scope;try{
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
  if(wfHudTrace::edgeActive())wfHudTrace::invalidate(this);
#endif
  resetContext();backbufferRtvs.clear();auto hr=inner->ResizeBuffers1(buffer_count, width, height, format, flags, node_mask, present_queue);if(SUCCEEDED(hr))resized();return hr;}catch(...){broken=true;return DXGI_ERROR_DEVICE_RESET;}}
 HRESULT STDMETHODCALLTYPE SetHDRMetaData(DXGI_HDR_METADATA_TYPE type, UINT size, void *metadata) override {return inner->SetHDRMetaData(type, size, metadata);}
};
// The swapchain has been created before the game builds its RTVs. Observe
// CreateRenderTargetView then, rather than guessing a resource from viewport
// size or a later transition barrier. The hook is removed with the last swap.
static void STDMETHODCALLTYPE observeCreateRtv(ID3D12Device* device,ID3D12Resource* resource,const D3D12_RENDER_TARGET_VIEW_DESC* desc,D3D12_CPU_DESCRIPTOR_HANDLE handle){
#ifdef WF_FG401_GAME
    wfCamera401::rtv(device,resource,handle);
#endif
 CreateRtv original=nullptr;
 {std::lock_guard<std::mutex> l(rtvHookMutex);void** table=*reinterpret_cast<void***>(device);for(const auto& h:rtvHooks)if(h.table==table){original=h.original;break;}}
 if(!original)return;
 original(device,resource,desc,handle);
 try {std::lock_guard<std::mutex> l(registryMutex);for(auto s:swaps)if(s->device==device)s->noteRtv(handle,resource);}catch(...){}
}
static bool installRtvHook(ID3D12Device* device){
 if(!device)return false;
 constexpr unsigned slot=20; // ID3D12Device::CreateRenderTargetView
 void** table=*reinterpret_cast<void***>(device);
 std::lock_guard<std::mutex> l(rtvHookMutex);
 for(auto& h:rtvHooks)if(h.table==table){
  if(h.active)return true;
  DWORD old=0,unused=0;if(!VirtualProtect(table+slot,sizeof(void*),PAGE_READWRITE,&old))return false;
  if(table[slot]!=reinterpret_cast<void*>(h.original)){VirtualProtect(table+slot,sizeof(void*),old,&unused);return false;}
  table[slot]=reinterpret_cast<void*>(&observeCreateRtv);h.active=true;
  VirtualProtect(table+slot,sizeof(void*),old,&unused);return true;
 }
 DWORD old=0,unused=0;
 if(!VirtualProtect(table+slot,sizeof(void*),PAGE_READWRITE,&old))return false;
 auto original=reinterpret_cast<CreateRtv>(table[slot]);
 if(reinterpret_cast<void*>(original)==reinterpret_cast<void*>(&observeCreateRtv)){VirtualProtect(table+slot,sizeof(void*),old,&unused);return false;}
 try{rtvHooks.push_back({table,original,true});}catch(...){VirtualProtect(table+slot,sizeof(void*),old,&unused);return false;}
 table[slot]=reinterpret_cast<void*>(&observeCreateRtv);
 VirtualProtect(table+slot,sizeof(void*),old,&unused);
 return true;
}
static void restoreRtvHooks(){
 std::lock_guard<std::mutex> l(rtvHookMutex);
 constexpr unsigned slot=20;
 for(auto& h:rtvHooks)if(h.active){DWORD old=0,unused=0;if(VirtualProtect(h.table+slot,sizeof(void*),PAGE_READWRITE,&old)){
  if(h.table[slot]==reinterpret_cast<void*>(&observeCreateRtv)){h.table[slot]=reinterpret_cast<void*>(h.original);h.active=false;}
  VirtualProtect(h.table+slot,sizeof(void*),old,&unused);
 }}
}
static bool createSwap(IDXGIFactory* factory,IUnknown* device,HWND hwnd,const DXGI_SWAP_CHAIN_DESC1* desc,const DXGI_SWAP_CHAIN_FULLSCREEN_DESC* fullscreen,IDXGIOutput* restrictOutput,IDXGISwapChain1** result,HRESULT& status){
 if(insideSdk||!requested())return false;
 if(!device||!desc||!result||restrictOutput||(fullscreen&&!fullscreen->Windowed)||!desc->Width||!desc->Height||desc->SampleDesc.Count!=1||(desc->Format!=DXGI_FORMAT_R8G8B8A8_UNORM&&desc->Format!=DXGI_FORMAT_B8G8R8A8_UNORM)){
  fprintf(stderr,"FG_GAME_FALLBACK create=unsupported_swapchain format=%u windowed=%u\n",desc?unsigned(desc->Format):0u,fullscreen?unsigned(fullscreen->Windowed):1u);return false;
 }
 ID3D12CommandQueue* queue=nullptr;if(FAILED(device->QueryInterface(IID_PPV_ARGS(&queue))))return false;
 try {SdkScope scope;std::unique_ptr<Swap> obj(new Swap(queue));queue->Release();queue=nullptr;obj->desc=*desc;
  wchar_t path[32768]{};HMODULE self=nullptr;FrameGenerationBridge::need(GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,reinterpret_cast<LPCWSTR>(&createSwap),&self),"FG proxy module");
  DWORD n=GetModuleFileNameW(self,path,32768);FrameGenerationBridge::need(n&&n<32768,"FG proxy path");std::wstring dll(path,n);auto slash=dll.find_last_of(L"\\/");FrameGenerationBridge::need(slash!=std::wstring::npos,"FG proxy directory");dll.resize(slash+1);dll+=L"amd_fidelityfx_framegeneration_dx12.dll";
  // The process-scoped launcher keeps the game's original FG provider in a
  // distinct temporary file. Use it for games that do not load FG themselves.
  wchar_t originalFg[32768]{};
  const DWORD originalFgLength=GetEnvironmentVariableW(L"METAL_FSR4_ORIGINAL_FG",originalFg,32768);
  FrameGenerationBridge::need(originalFgLength<32768,"FG original path length");
  if(originalFgLength){
   const bool absolute=originalFgLength>=3&&
       ((originalFg[0]>=L'A'&&originalFg[0]<=L'Z')||(originalFg[0]>=L'a'&&originalFg[0]<=L'z'))&&
       originalFg[1]==L':'&&(originalFg[2]==L'\\'||originalFg[2]==L'/');
   FrameGenerationBridge::need(absolute,"FG original absolute path");
   dll.assign(originalFg,originalFgLength);
  }
#ifdef WF_FG401_GAME
  if(obj->test401){
   wfGame401::log("SWAP width=%u height=%u format=%u boundary=%u",desc->Width,desc->Height,UINT(desc->Format),unsigned(obj->amdQueueCapture));
   if(!obj->amdQueueCapture||!wfGame401::extent::display(desc->Width,desc->Height)||!originalFgLength)return false;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
   obj->startup401.claim();
#endif
  }
#endif
#ifdef WF_FG402_METALFX_LIVE
  if(Swap::metalFxRequested(obj->metalFxGame)){
   FrameGenerationBridge::need(obj->test401&&desc->Format==DXGI_FORMAT_R8G8B8A8_UNORM,
                               "MetalFX requires RGBA8 and the diagnostic adapter");
   ffxCreateContextDescFrameGeneration options{};
   options.displaySize={desc->Width,desc->Height};options.maxRenderSize={1720,720};
   options.backBufferFormat=ffxApiGetSurfaceFormatDX12(desc->Format);
   options.flags=FFX_FRAMEGENERATION_ENABLE_DEPTH_INVERTED;
   // The legacy provider configures the SDK swapchain. Its frame generation
   // dispatch is never invoked when generateMetalFx owns the callback.
   obj->fg.init(obj->device,options,dll.c_str(),false);
   obj->contextFlags=FFX_UPSCALE_ENABLE_DEPTH_INVERTED;
   obj->metalFx=std::make_unique<wfMetalFxLive::D3D12>(obj->metalFxGame);
   wfGame401::log("MFX_MODE enabled=1");
   if(obj->metalFxGame)wfGame401::log("MFX_GAME mode=performance source=fsr_camera");
  }
#endif
  obj->fg.openModule(dll.c_str());obj->fg.W=desc->Width;obj->fg.H=desc->Height;
  auto copy=*desc;obj->inner=obj->fg.makeSwap(hwnd,factory,obj->queue,&copy);
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
  // Compare the SDK's default pacing with a half-interval target. The
  // swapchain provider version can differ from the FG provider version.
  if(obj->amdQueueCapture) {
   ffxQueryGetProviderVersion version{};
   version.header.type=FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
   auto providerRc=obj->fg.query(&obj->fg.swapContext,&version.header);
   fprintf(stderr,"FG_PACING_SWAPCHAIN query=%u version=%s\n",unsigned(providerRc),
           (providerRc==0&&version.versionName)?version.versionName:"unknown");
   char mode[16]{};
   DWORD length=GetEnvironmentVariableA("METAL_FG_AMD_PACING",mode,sizeof(mode));
   FfxApiSwapchainFramePacingTuning tuning{0.f,0.f,false,2,false};
   bool configureTuning=length==4 && !strcmp(mode,"even");
#ifdef WF_FG402_CUBE
   cube402::inspectSwapchain(obj->fg,obj->device,version,obj->inner);
   // AMD's suggested tunings for recovery after a change in scene complexity.
   if(length==5 && !strcmp(mode,"set-b")){
    tuning={.01f,.3f,false,2,false};configureTuning=true;
   }else if(length==5 && !strcmp(mode,"set-a")){
    tuning={.75f,.1f,false,2,false};configureTuning=true;
   }else if(length==5 && !strcmp(mode,"fence")){
    tuning={.1f,.1f,false,2,true};configureTuning=true;
   }
#endif
   if(configureTuning) {
    ffxConfigureDescFrameGenerationSwapChainKeyValueDX12 kv{};
    kv.header.type=FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_KEYVALUE_DX12;
    kv.key=FFX_API_CONFIGURE_FG_SWAPCHAIN_KEY_FRAMEPACINGTUNING;
    kv.ptr=&tuning;
    const auto rc=obj->fg.configure(&obj->fg.swapContext,&kv.header);
    fprintf(stderr,"FG_PACING mode=%s rc=%u\n",mode,unsigned(rc));
   }else std::fputs("FG_PACING mode=default\n",stderr);
  }
#endif
  if(obj->amdQueueCapture){
   FrameGenerationBridge::need(wfFgQueue::ensure(obj->queue),"FG shared queue observer");
   wfHudTrace::install(obj->device);
  }
#ifdef WF_FG401_GAME
  if(obj->test401){
   wfGame401::diagnostics();
   if(obj->paceInput==wfGame401::InputPacing::Mode::Fraction)wfGame401::log("INPUT_POLICY enabled=1 fraction=39 cap_us=16000");
   if(obj->paceInput==wfGame401::InputPacing::Mode::Two)wfGame401::log("INPUT_POLICY enabled=2 target_lead=2 divisor=7 cap_us=5000");
   if(obj->paceInput==wfGame401::InputPacing::Mode::Cadence)wfGame401::log("INPUT_POLICY enabled=3 target_lead=2 fraction=32 cap_us=20000");
   if(obj->paceInput==wfGame401::InputPacing::Mode::Overlap)wfGame401::log("INPUT_POLICY enabled=4 target_lead=2 handoff=metal cap_us=20000");
#ifdef WF_FG402_METALFX_LIVE
   if(!obj->metalFx){
#endif
    wfCamera401::install(obj->device,obj->queue,wfGame401::log);
    obj->startup401.begin<SdkScope>(obj->fg,obj->device,*desc);
#ifdef WF_FG401_CUBE_TIMING
    // Keep compiler work out of the first upscaler-only measurement.
    obj->startup401.finish();
#endif
#ifdef WF_FG402_METALFX_LIVE
   }
#endif
  }
#endif
  {std::lock_guard<std::mutex> l(registryMutex);swaps.push_back(obj.get());}
  fprintf(stderr,"FG_RTV_TRACKER installed=%u\n",unsigned(installRtvHook(obj->device)));
#ifdef WF_FG401_GAME
  if(obj->test401)wfGame401::log("SWAP_READY sdk=1 queue=1");
#endif
  *result=static_cast<IDXGISwapChain1*>(obj.release());status=S_OK;fprintf(stderr,"FG_GAME_SWAPCHAIN attached=1 output=%ux%u\n",desc->Width,desc->Height);return true;
 }catch(const std::exception& e){if(queue)queue->Release();
#ifdef WF_FG401_GAME
  wfGame401::log("ERROR swap=%s",e.what());
#endif
  fprintf(stderr,"FG_GAME_FALLBACK create=%s\n",e.what());status=E_FAIL;return false;}
}
class Factory final:public IDXGIFactory7 {
 std::atomic<ULONG> refs{1};IDXGIFactory* inner;
public:
 explicit Factory(IDXGIFactory* ptr):inner(ptr){}
 ~Factory(){inner->Release();}
 HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid,void** result) override {
  if(!result)return E_POINTER;*result=nullptr;
  if(iid==__uuidof(IUnknown)||iid==__uuidof(IDXGIObject)||iid==__uuidof(IDXGIFactory)||iid==__uuidof(IDXGIFactory1)||iid==__uuidof(IDXGIFactory2)||iid==__uuidof(IDXGIFactory3)||iid==__uuidof(IDXGIFactory4)||iid==__uuidof(IDXGIFactory5)||iid==__uuidof(IDXGIFactory6)||iid==__uuidof(IDXGIFactory7)){
   IUnknown* supported=nullptr;HRESULT hr=inner->QueryInterface(iid,reinterpret_cast<void**>(&supported));if(FAILED(hr))return hr;supported->Release();*result=static_cast<IDXGIFactory7*>(this);AddRef();return S_OK;
  }return E_NOINTERFACE;
 }
 ULONG STDMETHODCALLTYPE AddRef() override{return ++refs;}
 ULONG STDMETHODCALLTYPE Release() override{ULONG n=--refs;if(!n)delete this;return n;}
 HRESULT STDMETHODCALLTYPE SetPrivateData(REFGUID guid, UINT data_size, const void *data) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->SetPrivateData(guid, data_size, data);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE SetPrivateDataInterface(REFGUID guid, const IUnknown *object) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->SetPrivateDataInterface(guid, object);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE GetPrivateData(REFGUID guid, UINT *data_size, void *data) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->GetPrivateData(guid, data_size, data);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE GetParent(REFIID riid, void **parent) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->GetParent(riid, parent);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE EnumAdapters(UINT adapter_idx, IDXGIAdapter **adapter) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->EnumAdapters(adapter_idx, adapter);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE MakeWindowAssociation(HWND window, UINT flags) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->MakeWindowAssociation(window, flags);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE GetWindowAssociation(HWND *window) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->GetWindowAssociation(window);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE CreateSwapChain(IUnknown* device,DXGI_SWAP_CHAIN_DESC* desc,IDXGISwapChain** swapchain) override {
   DXGI_SWAP_CHAIN_DESC descFixed{};
   if(desc&&!desc->Windowed&&desc->BufferDesc.RefreshRate.Numerator&&desc->BufferDesc.RefreshRate.Numerator<=30u*desc->BufferDesc.RefreshRate.Denominator){descFixed=*desc;descFixed.BufferDesc.RefreshRate.Numerator=0;descFixed.BufferDesc.RefreshRate.Denominator=0;desc=&descFixed;fprintf(stderr,"FG_REFRESH_CLAMP from=%u/%u to=auto (CreateSwapChain)\n",desc->BufferDesc.RefreshRate.Numerator,desc->BufferDesc.RefreshRate.Denominator);}
  if(desc&&swapchain){
   DXGI_SWAP_CHAIN_DESC1 modern{};modern.Width=desc->BufferDesc.Width;modern.Height=desc->BufferDesc.Height;modern.Format=desc->BufferDesc.Format;modern.SampleDesc=desc->SampleDesc;modern.BufferUsage=desc->BufferUsage;modern.BufferCount=desc->BufferCount;modern.Scaling=DXGI_SCALING_STRETCH;modern.SwapEffect=desc->SwapEffect;modern.AlphaMode=DXGI_ALPHA_MODE_IGNORE;modern.Flags=desc->Flags;
   DXGI_SWAP_CHAIN_FULLSCREEN_DESC fullscreen{};fullscreen.Windowed=desc->Windowed;fullscreen.RefreshRate=desc->BufferDesc.RefreshRate;fullscreen.ScanlineOrdering=desc->BufferDesc.ScanlineOrdering;fullscreen.Scaling=desc->BufferDesc.Scaling;
   IDXGISwapChain1* result=nullptr;HRESULT hr=E_FAIL;
   if(createSwap(inner,device,desc->OutputWindow,&modern,&fullscreen,nullptr,&result,hr)){
    if(FAILED(hr))return hr;hr=result->QueryInterface(IID_PPV_ARGS(swapchain));result->Release();return hr;
   }
  }
  return inner->CreateSwapChain(device,desc,swapchain);
 }
 HRESULT STDMETHODCALLTYPE CreateSoftwareAdapter(HMODULE swrast, IDXGIAdapter **adapter) override {IDXGIFactory* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->CreateSoftwareAdapter(swrast, adapter);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE EnumAdapters1(UINT Adapter, IDXGIAdapter1 **ppAdapter) override {IDXGIFactory1* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->EnumAdapters1(Adapter, ppAdapter);target->Release();return result;}
 WINBOOL STDMETHODCALLTYPE IsCurrent() override {IDXGIFactory1* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return 0;}auto result=target->IsCurrent();target->Release();return result;}
 WINBOOL STDMETHODCALLTYPE IsWindowedStereoEnabled() override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return 0;}auto result=target->IsWindowedStereoEnabled();target->Release();return result;}
 HRESULT STDMETHODCALLTYPE CreateSwapChainForHwnd(IUnknown *pDevice, HWND hWnd, const DXGI_SWAP_CHAIN_DESC1 *pDesc, const DXGI_SWAP_CHAIN_FULLSCREEN_DESC *pFullscreenDesc, IDXGIOutput *pRestrictToOutput, IDXGISwapChain1 **ppSwapChain) override {DXGI_SWAP_CHAIN_FULLSCREEN_DESC fsFixed{};const DXGI_SWAP_CHAIN_FULLSCREEN_DESC* fsUse=pFullscreenDesc;if(pFullscreenDesc&&!pFullscreenDesc->Windowed&&pFullscreenDesc->RefreshRate.Numerator&&pFullscreenDesc->RefreshRate.Numerator<=30u*pFullscreenDesc->RefreshRate.Denominator){fsFixed=*pFullscreenDesc;fsFixed.RefreshRate.Numerator=0;fsFixed.RefreshRate.Denominator=0;fsUse=&fsFixed;fprintf(stderr,"FG_REFRESH_CLAMP from=%u/%u to=auto (CreateSwapChainForHwnd)\n",pFullscreenDesc->RefreshRate.Numerator,pFullscreenDesc->RefreshRate.Denominator);}IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}HRESULT intercepted=E_FAIL;if(createSwap(inner,pDevice, hWnd, pDesc, fsUse, pRestrictToOutput, ppSwapChain,intercepted)){target->Release();return intercepted;}auto result=target->CreateSwapChainForHwnd(pDevice, hWnd, pDesc, fsUse, pRestrictToOutput, ppSwapChain);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE CreateSwapChainForCoreWindow(IUnknown *pDevice, IUnknown *pWindow, const DXGI_SWAP_CHAIN_DESC1 *pDesc, IDXGIOutput *pRestrictToOutput, IDXGISwapChain1 **ppSwapChain) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->CreateSwapChainForCoreWindow(pDevice, pWindow, pDesc, pRestrictToOutput, ppSwapChain);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE GetSharedResourceAdapterLuid(HANDLE hResource, LUID *pLuid) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->GetSharedResourceAdapterLuid(hResource, pLuid);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE RegisterStereoStatusWindow(HWND WindowHandle, UINT wMsg, DWORD *pdwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->RegisterStereoStatusWindow(WindowHandle, wMsg, pdwCookie);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE RegisterStereoStatusEvent(HANDLE hEvent, DWORD *pdwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->RegisterStereoStatusEvent(hEvent, pdwCookie);target->Release();return result;}
 void STDMETHODCALLTYPE UnregisterStereoStatus(DWORD dwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return;}target->UnregisterStereoStatus(dwCookie);target->Release();}
 HRESULT STDMETHODCALLTYPE RegisterOcclusionStatusWindow(HWND WindowHandle, UINT wMsg, DWORD *pdwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->RegisterOcclusionStatusWindow(WindowHandle, wMsg, pdwCookie);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE RegisterOcclusionStatusEvent(HANDLE hEvent, DWORD *pdwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->RegisterOcclusionStatusEvent(hEvent, pdwCookie);target->Release();return result;}
 void STDMETHODCALLTYPE UnregisterOcclusionStatus(DWORD dwCookie) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return;}target->UnregisterOcclusionStatus(dwCookie);target->Release();}
 HRESULT STDMETHODCALLTYPE CreateSwapChainForComposition(IUnknown *pDevice, const DXGI_SWAP_CHAIN_DESC1 *pDesc, IDXGIOutput *pRestrictToOutput, IDXGISwapChain1 **ppSwapChain) override {IDXGIFactory2* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->CreateSwapChainForComposition(pDevice, pDesc, pRestrictToOutput, ppSwapChain);target->Release();return result;}
 UINT STDMETHODCALLTYPE GetCreationFlags() override {IDXGIFactory3* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return 0;}auto result=target->GetCreationFlags();target->Release();return result;}
 HRESULT STDMETHODCALLTYPE EnumAdapterByLuid(LUID luid, REFIID iid, void **adapter) override {IDXGIFactory4* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->EnumAdapterByLuid(luid, iid, adapter);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE EnumWarpAdapter(REFIID iid, void **adapter) override {IDXGIFactory4* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->EnumWarpAdapter(iid, adapter);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE CheckFeatureSupport(DXGI_FEATURE feature, void *support_data, UINT support_data_size) override {IDXGIFactory5* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->CheckFeatureSupport(feature, support_data, support_data_size);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE EnumAdapterByGpuPreference(UINT adapter_idx, DXGI_GPU_PREFERENCE gpu_preference, REFIID iid, void **adapter) override {IDXGIFactory6* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->EnumAdapterByGpuPreference(adapter_idx, gpu_preference, iid, adapter);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE RegisterAdaptersChangedEvent(HANDLE event, DWORD *cookie) override {IDXGIFactory7* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->RegisterAdaptersChangedEvent(event, cookie);target->Release();return result;}
 HRESULT STDMETHODCALLTYPE UnregisterAdaptersChangedEvent(DWORD cookie) override {IDXGIFactory7* target=nullptr;if(FAILED(inner->QueryInterface(IID_PPV_ARGS(&target)))){return E_NOINTERFACE;}auto result=target->UnregisterAdaptersChangedEvent(cookie);target->Release();return result;}
};
static void wrapFactory(REFIID iid,void** value){
 if(insideSdk||!requested()||!value||!*value)return;
 auto original=static_cast<IUnknown*>(*value);IDXGIFactory* base=nullptr;if(FAILED(original->QueryInterface(IID_PPV_ARGS(&base))))return;
 try {auto wrapper=new Factory(base);void* result=nullptr;HRESULT hr=wrapper->QueryInterface(iid,&result);wrapper->Release();if(SUCCEEDED(hr)){original->Release();*value=result;}}catch(...){base->Release();}
}
}
static const char* wfFgQueue::captureQueueBoundary(ID3D12CommandQueue* queue,const wfHudTrace::EdgePlan& plan,bool afterHud){
 Microsoft::WRL::ComPtr<wfGameFg::Swap> swap;
 {
  std::unique_lock<std::mutex> registry(wfGameFg::registryMutex,std::try_to_lock);
  if(!registry)return "swap_registry_busy";
  for(auto* candidate:wfGameFg::swaps)if(candidate==plan.owner&&candidate->queue==queue&&candidate->tryAddRef()){
   swap.Attach(candidate);
   break;
  }
 }
 if(!swap)return "swap_not_found";
 std::unique_lock<std::recursive_mutex> lock(swap->mutex,std::try_to_lock);
 if(!lock)return "swap_busy";
 if(!wfHudTrace::current(plan))return "frame_changed";
#ifdef WF_FG401_ASYNC
 if(afterHud && wfGame401::earlySelected() && plan.after==D3D12_RESOURCE_STATE_PRESENT &&
    swap->test401 && swap->prepared && !swap->broken && swap->startup401.state){
  wfGameFg::SdkScope scope;
  try{
   wfGame401::recordEarly(*swap->startup401.state,plan.target.Get());
#ifdef WF_FG402_INLINE_EARLY
   if(plan.preparedInline && (swap->fg.frames<=5 || swap->fg.frames%120==0))
    wfGame401::log("INLINE_RECORD id=%llu registered=%u",swap->fg.frames-1,
        unsigned(swap->startup401.state->early.registered));
#ifdef WF_FG402_SPLIT_PRESENT
   if(plan.preparedInline && plan.before==D3D12_RESOURCE_STATE_RENDER_TARGET &&
      swap->startup401.state->early.registered && (swap->fg.frames<=5 || swap->fg.frames%120==0))
    wfGame401::log("INLINE_PRESENT id=%llu recording=%u",swap->fg.frames-1,plan.recording);
#endif
#endif
  }catch(const std::exception& e){
   swap->broken=true;wfGame401::log("ERROR early_record=%s",e.what());
  }
 }
#endif
#ifdef WF_FG401_HUD_TIMING
 if(afterHud)return swap->markSubmittedHud();
#else
 if(afterHud)return "record_checked";
#endif
 return swap->captureAtQueueBoundary(plan);
}
extern "C" __declspec(dllexport) BOOL WINAPI WfFgBindQueueObserver(ID3D12CommandQueue* queue,
    wfFgQueue::Execute observer,wfFgQueue::Execute* downstream){
 try{return wfFgQueue::bindUpscale(queue,observer,downstream)?TRUE:FALSE;}
 catch(const std::exception& e){fprintf(stderr,"FG_QUEUE_OBSERVER bind_error=%s\n",e.what());return FALSE;}
}
static unsigned prepareUpscale(const ffxDispatchDescUpscale* input,UINT createFlags,bool gameUpscale){
 if(!input)return 0;
 try {ID3D12Device* device=nullptr;auto list=static_cast<ID3D12GraphicsCommandList*>(input->commandList);if(!list||FAILED(list->GetDevice(IID_PPV_ARGS(&device))))return 0;
  std::lock_guard<std::mutex> lock(wfGameFg::registryMutex);wfGameFg::Swap* selected=nullptr;unsigned matches=0;
  for(auto swap:wfGameFg::swaps){std::lock_guard<std::recursive_mutex> l(swap->mutex);if(swap->device==device&&(!input->upscaleSize.width||input->upscaleSize.width==swap->desc.Width)&&(!input->upscaleSize.height||input->upscaleSize.height==swap->desc.Height)){selected=swap;++matches;}}
  device->Release();if(matches!=1)return 0;return selected->feed(*input,createFlags,gameUpscale)?1:0;
 }catch(const std::exception& e){
#ifdef WF_FG401_GAME
  if(wfGame401::requested())wfGame401::log("ERROR feed=%s",e.what());
#endif
  fprintf(stderr,"FG_GAME_FATAL prepare=%s\n",e.what());return 2;}
}
extern "C" __declspec(dllexport) unsigned WINAPI WfFgPrepareUpscale(const ffxDispatchDescUpscale* input,UINT createFlags){
 return prepareUpscale(input,createFlags,false);
}
extern "C" __declspec(dllexport) unsigned WINAPI WfFgPrepareOriginalUpscale(const ffxDispatchDescUpscale* input,UINT createFlags){
 return prepareUpscale(input,createFlags,true);
}
extern "C" __declspec(dllexport) unsigned WINAPI WfFgProbeDrain(){
 try{std::lock_guard<std::mutex> lock(wfGameFg::registryMutex);unsigned total=0;for(auto s:wfGameFg::swaps){std::lock_guard<std::recursive_mutex> l(s->mutex);s->fg.drain();
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
 s->startup401.retire();
#endif
 total+=s->fg.generatedCallbacks.load();}return total;}catch(...){return 0;}
}

extern "C" __declspec(dllexport) unsigned WINAPI WfFgProbeGenerated(){
 std::lock_guard<std::mutex> lock(wfGameFg::registryMutex);unsigned total=0;
 for(auto s:wfGameFg::swaps)total+=s->fg.generatedCallbacks.load();
 return total;
}

extern "C" __declspec(dllexport) unsigned WINAPI WfFgCaptureBeforeUi(ID3D12GraphicsCommandList* list,ID3D12Resource* color,D3D12_RESOURCE_STATES state){
 if(!list||!color)return 0;
 try{std::lock_guard<std::mutex> lock(wfGameFg::registryMutex);for(auto s:wfGameFg::swaps)if(s->captureBeforeUi(list,color,state))return 1;}catch(const std::exception& e){fprintf(stderr,"FG_HUDLESS_CAPTURE_ERROR reason=%s\n",e.what());}
 return 0;
}

// WineForge-Internal: fsr4/observed-backbuffer-ui-boundary-v2.
// Accept only a resource whose identity and tracked state were observed by the
// continuation hook. Guessing that the current swapchain buffer is in render-
// target state produced a black KCD2 image when the first partial draw belonged
// to another render target.
extern "C" __declspec(dllexport) unsigned WINAPI WfFgCaptureBeforeUiBoundary(
    ID3D12GraphicsCommandList* list,ID3D12Resource* color,D3D12_RESOURCE_STATES state){
 if(!list||!color)return 0;
 try{std::lock_guard<std::mutex> lock(wfGameFg::registryMutex);for(auto s:wfGameFg::swaps)if(s->captureBeforeUi(list,color,state,"first_partial_ui"))return 1;}catch(const std::exception& e){fprintf(stderr,"FG_HUDLESS_CAPTURE_ERROR reason=%s\n",e.what());}
 return 0;
}
static unsigned captureBeforeUiRtv(ID3D12GraphicsCommandList* list,ID3D12Device* device,
                                  D3D12_CPU_DESCRIPTOR_HANDLE handle,const char* boundary){
 if(!list||!device||!handle.ptr)return 0;
 try{std::lock_guard<std::mutex> l(wfGameFg::registryMutex);for(auto s:wfGameFg::swaps)if(s->device==device){
  std::lock_guard<std::recursive_mutex> sl(s->mutex);
  auto* color=s->resourceForRtv(handle);
  if(color&&s->captureBeforeUi(list,color,D3D12_RESOURCE_STATE_RENDER_TARGET,boundary))return 1;
 }}catch(const std::exception& e){fprintf(stderr,"FG_HUDLESS_CAPTURE_ERROR reason=%s\n",e.what());}
 return 0;
}
extern "C" __declspec(dllexport) unsigned WINAPI WfFgCaptureBeforeUiRtv(
    ID3D12GraphicsCommandList* list,ID3D12Device* device,D3D12_CPU_DESCRIPTOR_HANDLE handle){
 return captureBeforeUiRtv(list,device,handle,"first_ui_rtv");
}
extern "C" __declspec(dllexport) void WINAPI WfFgTraceContinuation(
    ID3D12GraphicsCommandList* head,ID3D12GraphicsCommandList* tail){
 if(head&&tail)wfHudTrace::continuation(head,tail);
}
extern "C" __declspec(dllexport) void WINAPI WfFgHudTailSubmitted(
    ID3D12CommandQueue* queue,ID3D12GraphicsCommandList* head,ID3D12GraphicsCommandList* tail){
 if(queue&&head&&tail)wfHudTrace::submittedTail(queue,head,tail);
}
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
extern "C" __declspec(dllexport) unsigned WINAPI WfFgProbeCaptureBeforeHud(
    ID3D12GraphicsCommandList* list,ID3D12Device* device,D3D12_CPU_DESCRIPTOR_HANDLE handle){
 return captureBeforeUiRtv(list,device,handle,"probe_supplied_boundary");
}
extern "C" __declspec(dllexport) BOOL WINAPI WfFgProbeHudlessCounts(ID3D12Device* device,unsigned* captures,unsigned* missed){
 if(!device||!captures||!missed)return FALSE;
 std::lock_guard<std::mutex> l(wfGameFg::registryMutex);
 for(auto s:wfGameFg::swaps)if(s->device==device){
  std::lock_guard<std::recursive_mutex> sl(s->mutex);
  *captures=s->hudlessCaptures;*missed=s->missingHudlessReports;
  return TRUE;
 }
 return FALSE;
}
extern "C" __declspec(dllexport) ID3D12Resource* WINAPI WfFgProbeHudless(ID3D12Device* device){
 if(!device)return nullptr;
 std::lock_guard<std::mutex> l(wfGameFg::registryMutex);
 for(auto s:wfGameFg::swaps)if(s->device==device){
  std::lock_guard<std::recursive_mutex> sl(s->mutex);
  auto* captured=s->capturedScene.load(std::memory_order_acquire);
  if(captured){captured->AddRef();return captured;}
 }
 return nullptr;
}
#endif
