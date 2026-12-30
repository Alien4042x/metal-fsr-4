#pragma once
// Opt-in game adapter. No global installation and no fallback provider.
#include <chrono>
#include <thread>
#include <cstdarg>
#include <stdexcept>
#include <winternl.h>
using Clock=std::chrono::steady_clock;
static constexpr unsigned MaxFrames=2;
inline double elapsed(Clock::time_point a,Clock::time_point b){
    return std::chrono::duration<double>(b-a).count();
}
inline void need(bool ok,const char* s){FrameGenerationBridge::need(ok,s);}
inline void check(HRESULT hr,const char* s){FrameGenerationBridge::check(hr,s);}
#include "../tail/live.hpp"
#include "extent.hpp"
#include "triplet.hpp"
#include "ui_reference.hpp"
#include "input_wait.hpp"
#include "reset_window.hpp"
#ifdef WF_FG401_ASYNC
#include "async_mode.hpp"
#endif

namespace wfGame401 {
inline bool worldCamera(){
    static const bool enabled=[]{
        char mode[32]{};
        return GetEnvironmentVariableA("METAL_FG401_CAMERA",mode,sizeof(mode))==4 &&
               (!std::strcmp(mode,"auto") || !std::strcmp(mode,"kcd2"));
    }();
    return enabled;
}
inline bool requested(){
    char s[2]{};
    const bool yes=GetEnvironmentVariableA("METAL_FG401_GAME",s,2)==1 && s[0]=='1';
#ifdef WF_FG401_ASYNC
    if(yes)(void)asyncSelected();
#endif
    return yes;
}
inline void log(const char* fmt,...){
    static std::mutex guard;
    std::lock_guard<std::mutex> lock(guard);
    static FILE* file=[]()->FILE*{
        wchar_t path[4096]{};
        auto n=GetEnvironmentVariableW(L"METAL_FG_TRACE_PATH",path,4096);
        if(n<4||n>=4096||path[1]!=L':'||path[2]!=L'\\')return nullptr;
        return _wfopen(path,L"ab");
    }();
    auto dest=file?file:stderr;
    std::fprintf(dest,"KCD_FG401 pid=%lu ms=%llu ",GetCurrentProcessId(),GetTickCount64());
    va_list ap;va_start(ap,fmt);std::vfprintf(dest,fmt,ap);va_end(ap);
    std::fputc('\n',dest);std::fflush(dest);
}
// A running Windows Steam retains its original environment. A per-run
// marker opts only this DXGI instance into capture, without touching Steam,
// the Wine bottle or any game file. All paths stay relative to this session.
inline void diagnostics(){
    wchar_t trace[4096]{},tail[4096]{};
    auto n=GetEnvironmentVariableW(L"METAL_FG_TRACE_PATH",trace,4096);
    if(!n||n>=4096)return;
    std::wstring base(trace,n);
    auto slash=base.find_last_of(L"\\");
    if(slash==std::wstring::npos||base.substr(slash+1)!=L"dxgi.log")return;
    base.resize(slash+1);
    auto marker=GetFileAttributesW((base+L"diagnostics.enable").c_str());
    if(marker==INVALID_FILE_ATTRIBUTES||(marker&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)))return;
    auto folder=base+L"triplet";
    auto attr=GetFileAttributesW(folder.c_str());
    if(attr==INVALID_FILE_ATTRIBUTES||!(attr&FILE_ATTRIBUTE_DIRECTORY)||(attr&FILE_ATTRIBUTE_REPARSE_POINT))return;
    n=GetEnvironmentVariableW(L"WF_FG401_TAIL_LIB",tail,4096);
    if(!n||n>=4096)return;
    std::wstring native(tail,n);
    slash=native.find_last_of(L"\\");
    if(slash==std::wstring::npos)return;
    if(native.substr(slash+1)==L"tail.dylib"){
        native.replace(slash+1,std::wstring::npos,L"game.dylib");
        need(SetEnvironmentVariableW(L"WF_FG401_TAIL_LIB",native.c_str()),"warm library");
    }
    need(SetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",folder.c_str()) &&
         SetEnvironmentVariableW(L"METAL_FG401_CAMERA_PROBE", L"1"),"diagnostic mode");
    log("DIAGNOSTICS enabled=1 handoff=local");
}
}
#ifdef WF_FG401_QUEUE_STAMPS
#include "queue_stamps.hpp"
#endif
#if defined(WF_FG401_CUBE_TIMING) || defined(WF_FG401_ASYNC)
#include "overlap.hpp"
#endif
namespace wfGame401 {
struct Prepared {
    ID3D12Resource* clean=nullptr; // owned by Swap through the SDK drain
    bool reset=false;
    uint64_t id=UINT64_MAX;
    FgGroupList::Trace trace{};
#ifdef WF_FG401_CUBE_TIMING
    unsigned long long begin=0;
#endif
};
#ifdef WF_FG402_REFERENCE
class ReferenceGpu {
    std::mutex mutex;
    Microsoft::WRL::ComPtr<ID3D12Fence> fence;
    Microsoft::WRL::ComPtr<ID3D12CommandQueue> queue;
    std::array<UINT64,2> slots{};
    HANDLE reuseEvent=nullptr;
    UINT64 submitted=0, latestFrame=UINT64_MAX, reuseWaits=0;

    UINT64 completed() const {
        const auto value=fence->GetCompletedValue();
        need(value!=UINT64_MAX && value<=submitted,"reference GPU fence completion");
        return value;
    }

public:
    ~ReferenceGpu(){if(reuseEvent)CloseHandle(reuseEvent);}

    void init(ID3D12Device* device){
        wchar_t flag[2]{},image[MAX_PATH]{};
        if(GetEnvironmentVariableW(L"WF_CUBE_FG_GPU_FENCE",flag,2)!=1||flag[0]!=L'1')return;
        const auto length=GetModuleFileNameW(nullptr,image,MAX_PATH);
        const auto* name=length && length<MAX_PATH ? std::wcsrchr(image,L'\\') : nullptr;
        need(name&&!_wcsicmp(name+1,L"profile-cube.exe"),"reference GPU fence is exclusive to Cube");
        need(!GetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",nullptr,0),
             "reference GPU fence trial does not capture triplets");
        reuseEvent=CreateEventW(nullptr,FALSE,FALSE,nullptr);
        need(reuseEvent!=nullptr,"reference GPU slot event");
        check(device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(&fence)),"reference GPU fence");
    }

    bool enabled() const {return fence.Get()!=nullptr;}

    void beforeUiRecord(UINT64 id){
        if(!enabled())return;
        std::lock_guard<std::mutex> guard(mutex);
        const auto prior=slots[id%slots.size()];
        if(!prior || completed()>=prior)return;
        // The CPU writes the descriptor heap in place. Wait only when reuse
        // would overwrite a slot that the GPU has not finished consuming.
        ++reuseWaits;
        log("REFERENCE_GPU_REUSE_WAIT frame=%llu fence=%llu",id,prior);
        check(fence->SetEventOnCompletion(prior,reuseEvent),"reference GPU slot reuse event");
        need(WaitForSingleObject(reuseEvent,5000)==WAIT_OBJECT_0 && completed()>=prior,
             "reference GPU slot reuse timeout");
    }

    void submit(ID3D12CommandQueue* q,ID3D12CommandList*const* commands,UINT64 id){
        std::lock_guard<std::mutex> guard(mutex);
        if(!queue)queue=q;
        need(queue.Get()==q && id!=UINT64_MAX && (latestFrame==UINT64_MAX || id>latestFrame),
             "reference GPU submission order");
        DllNativeSplit::queueOriginal(q,1,commands);
        // The SDK still signals and waits for its own presentation dependency
        // after this submission returns. Our fence tracks the physical list for
        // descriptor reuse and the input pacing policy.
        const auto value=++submitted;
        check(q->Signal(fence.Get(),value),"reference GPU queue signal");
        slots[id%slots.size()]=value;
        latestFrame=id;
        log("REFERENCE_GPU frame=%llu fence=%llu",id,value);
    }

    MetalHandoff handoff(UINT64 id){
        if(!enabled())return {};
        std::lock_guard<std::mutex> guard(mutex);
        if(!submitted || latestFrame!=id)return {};
        return {nullptr,submitted,false,0,fence};
    }

    void verifyDrained(){
        if(!enabled())return;
        std::lock_guard<std::mutex> guard(mutex);
        const auto value=completed();
        need(value==submitted,"reference GPU SDK drain incomplete");
        log("REFERENCE_GPU_TOTAL submitted=%llu completed=%llu reuse_waits=%llu",
            submitted,value,reuseWaits);
    }
};
#endif
struct Session {
    TailTrial trial;
    Triplet triplet;
    UiReference ui;
#ifdef WF_FG402_REFERENCE
    ReferenceGpu referenceGpu;
#endif
#if defined(WF_FG401_CUBE_TIMING) || defined(WF_FG401_ASYNC)
    bench::Worker worker;
#endif
    FrameGenerationBridge* bridge=nullptr;
    PfnFfxDispatch dispatch=nullptr;
    std::array<Prepared,4> prepared{};
    std::atomic<bool> failed{false};
    uint64_t submission=0;
#ifdef WF_FG401_ASYNC
    struct {
        bool calibrated=false,recording=false,registered=false;
        D3D12_COMMAND_LIST_TYPE type=D3D12_COMMAND_LIST_TYPE_DIRECT;
        float minNits=0,maxNits=0;
        unsigned recorded=0,submitted=0;
        uint64_t id=0;
        InputPacing::Tick start=0,end=0;
    } early;
    void confirmEarly(){
        if(!early.registered)return;
        need(early.id==submission&&!worker.failed(),"early generation submission");
        ++early.submitted;
        ++bridge->generatedCallbacks;
        early.registered=false;
    }
    // Called only after disabling FG or releasing the SDK swapchain.
    void cancelEarly(){
        early.calibrated=false;
        if(!early.registered)return;
        need(!trial.split || !trial.split->submitted,"early list already queued");
        trial.pending.store(nullptr,std::memory_order_release);
        trial.split.reset();trial.middle.Reset();trial.allocator.Reset();
        early.registered=false;
        log("EARLY_CANCEL id=%llu",early.id);
    }
#endif
};
inline bool earlySelected(){
    static const bool enabled=[]{
        char flag[2]{};
        return GetEnvironmentVariableA("METAL_FG_EARLY_RECORD",flag,2)==1 && flag[0]=='1';
    }();
    return enabled;
}
inline std::atomic<Session*> live{nullptr};
inline bool compatible(const DXGI_SWAP_CHAIN_DESC1& d,const ffxDispatchDescUpscale& in,UINT flags,bool dynamic){
    static unsigned calls=0,previousWidth=0,previousHeight=0;
    static float lastFov=0;
    auto* s=live.load(std::memory_order_acquire);
    if(s&&s->failed.load())return false;
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
    if(s&&s->worker.failed())return false;
#endif
    if(++calls<=3||calls%600==0||previousWidth!=in.renderSize.width||previousHeight!=in.renderSize.height)
        log("INPUT calls=%u display=%ux%u render=%ux%u flags=%u near=%g far=%g fov=%g scale=%g",
            calls,d.Width,d.Height,in.renderSize.width,in.renderSize.height,flags,in.cameraNear,in.cameraFar,
            in.cameraFovAngleVertical,in.viewSpaceToMetersFactor);
    previousWidth=in.renderSize.width;previousHeight=in.renderSize.height;
    // KCD_LITE also resets on exposure/extent changes. Record the actual
    // request separately so projection changes can be matched to the cut.
    if(in.reset || lastFov!=in.cameraFovAngleVertical)
        log("VIEW calls=%u reset=%u fov=%.8g pre_exposure=%g jitter=%g,%g dt_ms=%g",
            calls,unsigned(in.reset),in.cameraFovAngleVertical,in.preExposure,
            in.jitterOffset.x,in.jitterOffset.y,in.frameTimeDelta);
    lastFov=in.cameraFovAngleVertical;
    return extent::render(d.Width,d.Height,in.renderSize.width,in.renderSize.height,dynamic)&&
           std::isfinite(in.jitterOffset.x)&&std::isfinite(in.jitterOffset.y)&&
           std::isfinite(in.motionVectorScale.x)&&std::isfinite(in.motionVectorScale.y)&&
           std::isfinite(in.frameTimeDelta)&&in.frameTimeDelta>0&&
           std::isfinite(in.cameraNear)&&std::isfinite(in.cameraFar)&&in.cameraFovAngleVertical>0&&
           in.cameraFovAngleVertical<3.141593f&&std::isfinite(in.viewSpaceToMetersFactor)&&in.viewSpaceToMetersFactor>=0;
}
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE) && defined(WF_FG401_ASYNC)
#define WF_FG_VALIDATE_BEFORE_REGISTER
// Both callers supply mutable descriptors (the AMD generation callback and
// recordEarly). The generic dispatch signature alone erases mutability.
inline ffxReturnCode_t skipGeneration(const ffxDispatchDescHeader* desc){
    auto* out=reinterpret_cast<ffxDispatchDescFrameGeneration*>(const_cast<ffxDispatchDescHeader*>(desc));
    out->numGeneratedFrames=0;
    return FFX_API_RETURN_OK;
}
#endif
inline ffxReturnCode_t dispatch(ffxContext* ctx,const ffxDispatchDescHeader* desc){
    auto* s=live.load(std::memory_order_acquire);
    if(!s||!desc)return FFX_API_RETURN_ERROR_PARAMETER;
    if(ctx!=&s->bridge->context)return s->dispatch(ctx,desc);
#ifdef WF_FG401_CUBE_TIMING
    const auto entry=bench::us();
#endif
    FgCapture176::ProviderScope scope;
#ifdef WF_FG_VALIDATE_BEFORE_REGISTER
    bool discardable=false;
    Microsoft::WRL::ComPtr<ID3D12CommandAllocator> allocator;
    Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList> prefix;
#endif
    try{
        if(desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2){
            auto pre=*reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
            auto& record=s->prepared[pre.frameID%s->prepared.size()];
            record=Prepared{};
#ifdef WF_FG401_CUBE_TIMING
            record.begin=entry;
#endif
            FgGroupList proxy(static_cast<ID3D12GraphicsCommandList*>(pre.commandList),record.trace);
            pre.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
            auto rc=s->dispatch(ctx,&pre.header);
            record.trace.prepared=record.trace.count;
            need(!rc&&record.trace.prepared==5,"PrepareV2 graph");
            record.reset=pre.reset;
            record.id=pre.frameID;
            return rc;
        }
        if(desc->type!=FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION)return s->dispatch(ctx,desc);
#ifdef WF_FG_VALIDATE_BEFORE_REGISTER
        // A rejected early recording still gets an ordinary callback at Present.
        if(s->failed.load())return skipGeneration(desc);
#endif
        auto fg=*reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
#ifdef WF_FG401_ASYNC
        if(earlySelected()&&!s->early.recording){
            // Learn the provider's actual SDR parameters on the ordinary
            // callback path after every reset. Never cache either texture.
            auto& e=s->early;
            need(!e.registered,"duplicate generation callback");
            if(fg.commandList)e.type=static_cast<ID3D12GraphicsCommandList*>(fg.commandList)->GetType();
            e.calibrated=fg.commandList && fg.numGeneratedFrames==1 && !fg.header.pNext &&
                fg.backbufferTransferFunction==FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB &&
                fg.presentColor.state==FFX_API_RESOURCE_STATE_PRESENT &&
                fg.outputs[0].state==FFX_API_RESOURCE_STATE_UNORDERED_ACCESS &&
                !fg.generationRect.left && !fg.generationRect.top &&
                fg.generationRect.width==int(s->bridge->W) && fg.generationRect.height==int(s->bridge->H);
            e.minNits=fg.minMaxLuminance[0];e.maxNits=fg.minMaxLuminance[1];
        }
#endif
        auto& t=s->trial;
#if defined(WF_FG401_CUBE_TIMING) || defined(WF_FG401_ASYNC)
        s->worker.reap(s->triplet);
        need(!s->worker.failed(),"async worker stopped");
#endif
        auto& record=s->prepared[fg.frameID%s->prepared.size()];
        auto* cmd=static_cast<ID3D12GraphicsCommandList*>(fg.commandList);
#ifdef WF_FG_VALIDATE_BEFORE_REGISTER
        need(!t.pending.load()&&!t.split&&!DllNativeSplit::current,"generation still pending");
        discardable=true;
        need((cmd||s->early.recording)&&record.id==fg.frameID,"generation order");
        auto* sdk=cmd;
        const auto type=cmd?cmd->GetType():s->early.type;
        need(type==D3D12_COMMAND_LIST_TYPE_DIRECT || type==D3D12_COMMAND_LIST_TYPE_COMPUTE,
             "unsupported FG queue type");
        check(t.device->CreateCommandAllocator(type,IID_PPV_ARGS(&allocator)),"FG prefix allocator");
        check(t.device->CreateCommandList(0,type,allocator.Get(),nullptr,IID_PPV_ARGS(&prefix)),"FG prefix list");
        cmd=prefix.Get();
#else
        need(cmd&&!t.pending.load()&&!t.split&&record.id==fg.frameID,"generation order");
#endif
        t.current=t.sequence?1:0;
        auto& f=t.frames[t.current];
        f=TailTrial::Frame{};
        f.trace=record.trace;
        record.id=UINT64_MAX;
        // The swapchain does not see the game's upscale descriptor. Carry
        // the matching PrepareV2 cut through to Generate, including resume.
        fg.reset=fg.reset || record.reset;
#ifdef WF_FG402_REFERENCE
        s->referenceGpu.beforeUiRecord(fg.frameID);
#endif
        s->ui.record(t.device,cmd,fg,record.clean);
#ifdef WF_FG402_REFERENCE
        // Test the same SDK inputs through all 191 translated D3D12 PSOs.
        // No Metal substitution is allowed on the reference path.
        if(t.variant==tail401::Fast){
            FgGroupList commands(cmd,f.trace);
            fg.commandList=static_cast<ID3D12GraphicsCommandList*>(&commands);
            auto rc=s->dispatch(ctx,&fg.header);
            need(!rc&&f.trace.count==196&&f.trace.executed==196,"reference graph count");
            for(unsigned p=0;p<191;++p)need(f.trace.order[p+5].pso==p,"reference graph order");
            if(!s->referenceGpu.enabled())s->triplet.record(t.device,cmd,fg,record.reset,record.clean);
            s->submission=fg.frameID;
            t.pending.store(cmd,std::memory_order_release);
            return rc;
        }
#endif
        TailTrial::List proxy(cmd,t,f);
        fg.commandList=static_cast<ID3D12GraphicsCommandList*>(&proxy);
        auto rc=s->dispatch(ctx,&fg.header);
        need(!rc&&f.trace.count==196&&f.intercepted==182&&f.trace.executed==14&&t.split,"generation graph");
#ifdef WF_FG401_CUBE_TIMING
        log("BENCH_RECORD seq=%u id=%llu prepare=%llu dispatch=%llu recorded=%llu",
            t.sequence+1,fg.frameID,record.begin,entry,bench::us());
        if(bench::mode.load()==bench::Exact && fg.frameID>=bench::snapshotAt())
#endif
        s->triplet.record(t.device,t.split->tail,fg,record.reset,record.clean);
#ifdef WF_FG_VALIDATE_BEFORE_REGISTER
        need(t.middle && fg.numGeneratedFrames==1,"generation output");
        t.split->privateAllocator=allocator;
        if(s->early.recording){
            // A successful query irrevocably registers a list for presentation.
            // Defer this until all graph and output checks have passed.
            ffxQueryDescFrameGenerationSwapChainInterpolationCommandListDX12 list{};
            list.header.type=FFX_API_QUERY_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_INTERPOLATIONCOMMANDLIST_DX12;
            fg.commandList=nullptr;
            list.pOutCommandList=&fg.commandList;
            need(!s->bridge->query(&s->bridge->swapContext,&list.header)&&fg.commandList,"early list");
            sdk=static_cast<ID3D12GraphicsCommandList*>(fg.commandList);
            s->early.registered=true;
            discardable=false;
        }
        t.split->attachValidated(sdk,&discardable);
        cmd=sdk;
#endif
        s->submission=fg.frameID;
        t.pending.store(cmd,std::memory_order_release);
        return rc;
    }catch(const std::exception& e){
        s->failed.store(true);
#ifdef WF_FG_VALIDATE_BEFORE_REGISTER
        auto& t=s->trial;
        if(discardable && (!t.split||!t.split->submitted)){
            t.split.reset();t.middle.Reset();t.allocator.Reset();
            log("FALLBACK generation=%s early=%u action=original",e.what(),unsigned(s->early.recording));
            return skipGeneration(desc);
        }
#endif
        log("ERROR dispatch=%s",e.what());
        return FFX_API_RETURN_ERROR_PARAMETER;
    }
}
#undef WF_FG_VALIDATE_BEFORE_REGISTER
// Reuse the game's one queue observer. Only the exact SDK list with a
// completed recording is intercepted. Keep normal game and upscaler traffic.
inline bool submit(ID3D12CommandQueue* q,UINT n,ID3D12CommandList*const* lists){
    auto* s=live.load(std::memory_order_acquire);
    if(!s||!lists||!n)return false;
    auto& t=s->trial;
    auto* target=t.pending.load(std::memory_order_acquire);
    if(!target||std::find(lists,lists+n,target)==lists+n)return false;
    try{
        auto& f=t.frames[t.current];
#ifdef WF_FG402_REFERENCE
        if(t.variant==tail401::Fast){
            need(!t.split&&n==1&&lists[0]==target&&f.trace.executed==196,"reference list");
            if(s->referenceGpu.enabled())s->referenceGpu.submit(q,lists,s->submission);
            else{
                DllNativeSplit::queueOriginal(q,n,lists);
                t.wait(q);
                s->triplet.complete(s->submission);
            }
#ifdef WF_FG401_ASYNC
            s->confirmEarly();
#endif
            log("REFERENCE frame=%llu metal=0 dx12=191",s->submission);
            ++t.sequence;
            t.pending.store(nullptr,std::memory_order_release);
            return true;
        }
#endif
        need(t.split && DllNativeSplit::current==t.split.get(),"lost FG recording");
#if defined(WF_FG401_CUBE_TIMING) || defined(WF_FG401_ASYNC)
        if(bench::pipeline()&&s->worker.post(t,q,n,lists,s->submission)){
#ifdef WF_FG401_ASYNC
            s->confirmEarly();
#endif
            t.pending.store(nullptr,std::memory_order_release);
            return true;
        }
#endif
#ifdef WF_FG401_CUBE_TIMING
        const bool exact=bench::mode.load()==bench::Exact;
        const auto entered=Clock::now();
        if(!exact)
#endif
        t.wait(q);
        const auto start=Clock::now();
        f.boundary=start;
        DllNativeSplit::executeImpl(q,n,lists);
#ifdef WF_FG401_CUBE_TIMING
        const auto submitted=Clock::now();
        if(!exact)
#endif
        t.wait(q);
#ifdef WF_FG401_CUBE_TIMING
        const auto drained=Clock::now();
#endif
        f.wall=elapsed(start,Clock::now())*1000;
        need(!t.split->abandoned&&t.split->submitted,"incomplete split");
        t.split->completion();
        need(t.split->completed&&f.dispatched==182&&f.stage[0].gpu>0&&f.stage[1].gpu>0,"incomplete Metal graph");
#ifdef WF_FG401_CUBE_TIMING
        const auto finished=Clock::now();
        need(t.split->fence->GetCompletedValue()==2,"expected tail fence 2");
        f.wall=elapsed(start,finished)*1000;
        bench::report(t.sequence+1,s->submission,q,n,f,entered,start,submitted,drained,finished);
#endif
        s->triplet.complete(s->submission);
        t.split.reset();t.middle.Reset();t.allocator.Reset();
#ifdef WF_FG401_ASYNC
        s->confirmEarly();
#endif
        const auto completed=++t.sequence;
        if(completed<=5||completed%60==0)
            log("DONE sequence=%u frame=%llu metal=%u dx12=%u shared=%u gpu_ms=%.4f wall_ms=%.4f",
                completed,s->submission,f.dispatched,f.trace.executed-5,unsigned(t.mappedRead==t.mappedWrite&&t.mappedRead),f.native,f.wall);
    }catch(const std::exception& e){
        s->failed.store(true);
        log("ERROR submission=%s",e.what());
    }
    t.pending.store(nullptr,std::memory_order_release);
    return true;
}
// The SDK swapchain keeps presenting unmodified frames while a second
// bridge constructs ONLY the provider. Publish it at an upscale boundary.
// The worker never writes the active bridge, or takes its presentation lock.
struct Startup {
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    // Reserve the observer before camera installation, including the time
    // between creating a splash window and its first upscale (if any).
    inline static std::atomic<bool> reserved{false};
    void claim(){
        bool free=false;
        need(reserved.compare_exchange_strong(free,true),"exclusive FG owner");
        static Session* const retained=new Session;
        state=retained;
    }
    void release(){
        if(!state)return;
        staged.close(); // A window can disappear before the first activate().
        auto& t=state->trial;
        if(TailTrial::active==&t){
            t.releaseGraph();
            t.frames.clear();t.weights={};t.fence.Reset();t.serial=0;
            t.device=nullptr;t.views.device=nullptr;
            TailTrial::active=nullptr;
        }
        state->ui={};
        state->triplet.close();
        state->bridge=nullptr;state->dispatch=nullptr;
        state->prepared={};state->submission=0;
        state->failed.store(false);
#ifdef WF_FG401_ASYNC
        state->early={};
#endif
        state=nullptr;
        reserved.store(false,std::memory_order_release);
    }
#endif
    std::thread worker;
    std::atomic<bool> ready{false};
    FrameGenerationBridge staged;
    Session* state=nullptr;
    DXGI_SWAP_CHAIN_DESC1 profile{};
    unsigned skipped=0;
    bool waitForTest=false;
    void finish(){if(worker.joinable())worker.join();}
    void retire(bool close=false){
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
        if(!state)return;
        if(close)state->worker.close(state->triplet);
        else state->worker.reap(state->triplet);
        if(state->worker.failed())state->failed.store(true);
#else
        (void)close;
#endif
    }
    ~Startup(){finish();}
    template<class Scope>
    void begin(FrameGenerationBridge& fg,ID3D12Device* device,const DXGI_SWAP_CHAIN_DESC1& d){
        char camera[32]{},wait[2]{};
        const auto length=GetEnvironmentVariableA("METAL_FG401_CAMERA",camera,sizeof(camera));
        need(worldCamera() || (length==11&&!strcmp(camera,"static-test")),"missing explicit camera mode");
        waitForTest=GetEnvironmentVariableA("METAL_FG401_WAIT_READY",wait,2)==1 && wait[0]=='1';
        need(!live.load()&&!TailTrial::active&&DllNativeSplit::queueOriginal,"exclusive FG owner");
        // Device method observers outlive the provider, including a failed
        // start. Install before concurrent game rendering begins.
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
        need(state,"missing FG reservation");
        state->triplet=Triplet{};
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
        state->worker.reopen();
#endif
#else
        static Session* const retained=new Session;
        state=retained;
#endif
        state->bridge=&fg;
        profile=d;
        const auto limit=extent::maximum(d.Width,d.Height);
        const auto start=Clock::now();
        log("START output=%ux%u maximum=%ux%u camera=%s",d.Width,d.Height,limit.width,limit.height,camera);
        state->ui.init(device,d);
        need(metalFgShaderCache::prepare(device),"AMD shader cache");
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
        for(auto& pipeline:metalFgShaderCache::pipelines)pipeline.store(nullptr);
        metalFgShaderCache::replaced.store(0);
#endif
        state->trial.init(device,"fast",false,true);
#ifdef WF_FG402_REFERENCE
        state->referenceGpu.init(device);
        need(!state->referenceGpu.enabled()||state->trial.variant==tail401::Fast,"reference GPU graph mode");
#endif
        wchar_t module[4096]{};
        auto n=GetModuleFileNameW(fg.module,module,4096);
        need(n&&n<4096,"FG module path");
        ffxCreateContextDescFrameGeneration options{};
        options.displaySize={d.Width,d.Height};
        options.maxRenderSize={limit.width,limit.height};
        options.backBufferFormat=ffxApiGetSurfaceFormatDX12(d.Format);
        options.flags=FFX_FRAMEGENERATION_ENABLE_DEPTH_INVERTED;
        auto installed=Clock::now();
        log("WARM_BEGIN synchronous_ms=%.3f test_wait=%u",elapsed(start,installed)*1000,unsigned(waitForTest));
        worker=std::thread([this,device,options,path=std::wstring(module,n),installed](){
            Scope sdk;
            try{
                state->trial.loadNative();
                auto native=Clock::now();
                log("METAL_READY native_ms=%.3f",elapsed(installed,native)*1000);
                FgCapture176::ProviderScope scope;
#ifdef WF_FG401_CUBE_TIMING
                const bool async=bench::useCompute();
                log("BENCH sdk_async=%u",unsigned(async));
#elif defined(WF_FG401_ASYNC)
                const bool async=asyncSelected();
                log("ASYNC enabled=%u",unsigned(async));
#else
                constexpr bool async=false;
#endif
                staged.init(device,options,path.c_str(),async,true);
                need(staged.activeProvider==FrameGenerationBridge::amdMlId&&staged.requireAmdMl,"provider mismatch");
                need(metalFgShaderCache::replaced.load()==78,"incomplete AMD shader cache");
                log("WARM_READY sdk_ms=%.3f background_ms=%.3f",elapsed(native,Clock::now())*1000,
                    elapsed(installed,Clock::now())*1000);
            }catch(const std::exception& e){
                state->failed.store(true);
                log("ERROR warmup=%s shaders=%u",e.what(),metalFgShaderCache::replaced.load());
            }catch(...){state->failed.store(true);log("ERROR warmup=unknown");}
            ready.store(true,std::memory_order_release);
        });
    }
    bool activate(FrameGenerationBridge& fg,UINT flags){
        if(!state||flags!=FFX_UPSCALE_ENABLE_DEPTH_INVERTED)return false;
        if(!waitForTest&&!ready.load(std::memory_order_acquire)){
            if(!skipped++)log("WARM_PENDING action=present_original");
            return false;
        }
        finish();
        if(state->failed.load()||!staged.context)return false;
        need(!fg.context&&fg.module==staged.module&&fg.dispatch==staged.dispatch&&state->bridge==&fg,
             "provider ownership");
        // The swapchain, module reference, mutexes and counters stay in fg.
        fg.providerOptions=staged.providerOptions;
        fg.maxRenderW=staged.maxRenderW;fg.maxRenderH=staged.maxRenderH;
        fg.activeProvider=staged.activeProvider;fg.mlProvider=staged.mlProvider;
        fg.legacyProvider=staged.legacyProvider;fg.requireAmdMl=true;
        fg.legacyCameraSupported=false;fg.asyncWorkloads=staged.asyncWorkloads;
        fg.providerDevice=staged.providerDevice;staged.providerDevice=nullptr;
        fg.context=staged.context;staged.context=nullptr;
        state->dispatch=fg.dispatch;
        live.store(state,std::memory_order_release);
        fg.dispatch=dispatch;
        log("CONTEXT version=%s id=%llx shaders=%u mode=fast skipped=%u",fg.mlName,
            fg.activeProvider,metalFgShaderCache::replaced.load(),skipped);
        return true;
    }
};
inline void prepare(FrameGenerationBridge& fg,ffxDispatchDescFrameGenerationPrepareV2 pre,bool enabled,FfxApiResource clean){
    auto* s=live.load(std::memory_order_acquire);
    need(s&&s->bridge==&fg,"invalid 401 session");
    if(enabled){
        need(clean.resource!=nullptr,"no HUD-less scene");
        // KCD2 leaves this field zero. Match the SDK's default of one
        // metre per view unit, while retaining every positive game value.
        if(pre.viewSpaceToMetersFactor==0){
            pre.viewSpaceToMetersFactor=1;
            if(!fg.frames)log("SCALE input=0 effective=1");
        }
        // The game path has already copied the checked view for this frame.
        // Keep a stationary transform only for explicit synthetic controls.
        if(!worldCamera())pre.cameraRight[0]=pre.cameraUp[1]=pre.cameraForward[2]=1;
        else if(fg.frames<5||fg.frames%120==0)
            log("CAMERA_PAYLOAD id=%u pos=%.9g,%.9g,%.9g right=%.9g,%.9g,%.9g up=%.9g,%.9g,%.9g forward=%.9g,%.9g,%.9g",
                fg.frames,pre.cameraPosition[0],pre.cameraPosition[1],pre.cameraPosition[2],
                pre.cameraRight[0],pre.cameraRight[1],pre.cameraRight[2],pre.cameraUp[0],pre.cameraUp[1],pre.cameraUp[2],
                pre.cameraForward[0],pre.cameraForward[1],pre.cameraForward[2]);
    }
    FgCapture176::ProviderScope scope;
    auto reference=clean;
    if(enabled&&s->ui.enabled){
        need(clean.state==FFX_API_RESOURCE_STATE_COMPUTE_READ,"UI reference input state");
        reference=ffxApiGetResourceDX12(s->ui.slots[fg.frames%2].image.Get(),FFX_API_RESOURCE_STATE_COMPUTE_READ);
    }
    fg.prepare(pre,enabled,nullptr,nullptr,reference);
    if(enabled){
        auto& r=s->prepared[(fg.frames-1)%s->prepared.size()];
        if(r.id==fg.frames-1 && clean.state==FFX_API_RESOURCE_STATE_COMPUTE_READ)
            r.clean=static_cast<ID3D12Resource*>(clean.resource);
    }
    if(enabled&&(fg.frames<5||fg.frames%120==0))
        log("PREPARE id=%u camera=%s hudless=1 shaders=%u",fg.frames-1,worldCamera()?"live":"static-test",metalFgShaderCache::replaced.load());
}
}
