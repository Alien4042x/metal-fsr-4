#pragma once

// Native FidelityFX games already own the swapchain, camera, HUD and callbacks.
// Only substitute the two verified ML regions inside their generation callback.
// The Metal library and device hooks currently support one live graph.
namespace wfNativeGraph {
struct Graph {
    std::mutex guard;
    TailTrial trial;
    std::array<wfGame401::Prepared,4> prepared{};
    Microsoft::WRL::ComPtr<ID3D12CommandAllocator> prefixAllocator;
    void* owner = nullptr;
    PfnFfxDispatch dispatch = nullptr;
    uint64_t frame = 0;
    bool broken = false;

    void clearRecording() {
        trial.pending.store(nullptr,std::memory_order_release);
        trial.split.reset();
        trial.middle.Reset();
        trial.allocator.Reset();
        prefixAllocator.Reset();
    }

    void release() {
        auto& t = trial;
        clearRecording();
        t.releaseGraph();
        for(auto& record:prepared) record={};
        owner=nullptr;
    }

    bool begin(void* key, ID3D12Device* device, ID3D12CommandQueue* queue, const wchar_t* path) {
        auto& t = trial;
        if (!key || !device || !queue || !path || owner || broken || wfGame401::live.load() ||
            !metalFgShaderCache::nativeReady.load() || !fsrSwitches::nativeFrameGeneration()) return false;
        Microsoft::WRL::ComPtr<ID3D12Device> queueDevice;
        if (FAILED(queue->GetDevice(IID_PPV_ARGS(&queueDevice))) || queueDevice.Get()!=device) return false;
        auto provider = metalFgShaderCache::nativeProvider.load();
        if (!provider) return false;
        dispatch=reinterpret_cast<PfnFfxDispatch>(GetProcAddress(provider,"ffxDispatch"));
        if (!dispatch || !wfFgQueue::ensure(queue)) return false;
        if (!TailTrial::active) t.init(device,"fast",false,true);
        if (TailTrial::active!=&t || t.device!=device) return false;
        // Pipeline pointers are valid only for this provider instance.
        for(auto& pipeline:metalFgShaderCache::pipelines) pipeline.store(nullptr);
        t.loadNative(path);
        owner=key;
        return true;
    }

    ffxReturnCode_t record(ffxContext* context, const ffxDispatchDescHeader* desc) {
        auto& t=trial;
        FgCapture176::ProviderScope capture;
        struct Scope {
            BOOL prior=metalFgShaderCache::setNativeScope(TRUE);
            ~Scope(){metalFgShaderCache::setNativeScope(prior);}
        } scope;
        if (desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2) {
            auto pre=*reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
            auto& record=prepared[pre.frameID%prepared.size()];
            record={};
            need(pre.commandList!=nullptr,"missing PrepareV2 command list");
            FgGroupList commands(static_cast<ID3D12GraphicsCommandList*>(pre.commandList),record.trace,UINT_MAX);
            pre.commandList=static_cast<ID3D12GraphicsCommandList*>(&commands);
            auto rc=dispatch(context,&pre.header);
            record.trace.prepared=record.trace.count;
            need(!rc && record.trace.count==5,"unexpected PrepareV2 graph");
            record.id=pre.frameID;
            record.reset=pre.reset;
            return rc;
        }
        need(desc->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION && !desc->pNext,"generation descriptor");
        auto fg=*reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
        auto& record=prepared[fg.frameID%prepared.size()];
        auto* sdk=static_cast<ID3D12GraphicsCommandList*>(fg.commandList);
        need(sdk && record.id==fg.frameID && record.trace.prepared==5 && fg.numGeneratedFrames==1 &&
             fg.presentColor.resource && fg.outputs[0].resource,"generation inputs");
        if(t.split && t.split->abandoned && !t.split->submitted) clearRecording();
        need(!t.pending.load() && !t.split && !DllNativeSplit::current,"generation still pending");
        t.current=t.sequence?1:0;
        auto& f=t.frames[t.current];
        f={};
        f.trace=record.trace;
        record.id=UINT64_MAX;
        fg.reset=fg.reset||record.reset;

        // Validate every grid, resource binding and PSO on private commands.
        // On a mismatch no partially recorded generation reaches the SDK list.
        Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList> prefix;
        const auto type=sdk->GetType();
        need(type==D3D12_COMMAND_LIST_TYPE_DIRECT || type==D3D12_COMMAND_LIST_TYPE_COMPUTE,
             "unsupported FG queue type");
        check(t.device->CreateCommandAllocator(type,IID_PPV_ARGS(&prefixAllocator)),"native FG allocator");
        check(t.device->CreateCommandList(0,type,prefixAllocator.Get(),nullptr,IID_PPV_ARGS(&prefix)),
              "native FG list");
        TailTrial::List commands(prefix.Get(),t,f);
        fg.commandList=static_cast<ID3D12GraphicsCommandList*>(&commands);
        const auto rc=dispatch(context,&fg.header);
        need(!rc && f.trace.count==196 && f.intercepted==182 && f.trace.executed==14 &&
             t.split && t.middle && fg.numGeneratedFrames==1,"native generation graph");
        t.split->attachValidated(sdk);
        frame=fg.frameID;
        t.pending.store(sdk,std::memory_order_release);
        return rc;
    }
};

// The device and queue method observers are pinned for the process lifetime.
// Context-owned mappings and the Metal graph are released after the SDK drain.
inline Graph& graph() {
    static auto* instance=new Graph;
    return *instance;
}

inline bool submit(ID3D12CommandQueue* queue,UINT count,ID3D12CommandList*const* lists) noexcept {
    if (!lists || !count || !metalFgShaderCache::nativeReady.load(std::memory_order_acquire)) return false;
    auto& g=graph();
    auto& t=g.trial;
    auto* target=t.pending.load(std::memory_order_acquire);
    if (!target || std::find(lists,lists+count,target)==lists+count) return false;
    std::lock_guard<std::mutex> lock(g.guard);
    if (t.pending.load()!=target) return false;
    if (t.split && t.split->abandoned && !t.split->submitted) {
        g.clearRecording();
        return false;
    }
    try {
        auto& f=t.frames[t.current];
        need(t.split && t.split.get()==DllNativeSplit::current,"missing generation list");
        f.boundary=Clock::now();
        DllNativeSplit::executeImpl(queue,count,lists);
        need(!t.split->abandoned && t.split->submitted,"incomplete submission");
        t.split->completion();
        need(t.split->completed && t.split->fence->GetCompletedValue()==2 &&
             f.dispatched==182 && f.stage[0].gpu>0 && f.stage[1].gpu>0,"generation fence");
        ++t.sequence;
        if(t.sequence<=8 || t.sequence%60==0)
            std::fprintf(stderr,"FG_NATIVE_DONE sequence=%u frame=%llu metal=%u dx12=%u gpu_ms=%.4f\n",
                         t.sequence,(unsigned long long)g.frame,f.dispatched,f.trace.executed-5,f.native);
        g.clearRecording();
    } catch (const std::exception& e) {
        // Never replay an already submitted head or free its in-flight resources.
        g.broken=true;
        t.pending.store(nullptr,std::memory_order_release);
        std::fprintf(stderr,"FG_NATIVE_FAILED submit=%s\n",e.what());
    }
    return true;
}
}

extern "C" __declspec(dllexport) BOOL WINAPI WfFgBeginNativeGraph(
    void* owner,ID3D12Device* device,ID3D12CommandQueue* queue,const wchar_t* path) noexcept {
    auto& g=wfNativeGraph::graph();
    std::lock_guard<std::mutex> lock(g.guard);
    try {return g.begin(owner,device,queue,path);}
    catch(const std::exception& e){
        g.broken=true;
        std::fprintf(stderr,"FG_NATIVE_FAILED init=%s\n",e.what());
        return FALSE;
    }
}

// Keep the legacy entry point for older loaders and for queue discovery.
// The new loader also requires this export before selecting the ML provider.
extern "C" __declspec(dllexport) BOOL WINAPI WfFgBeginNativeGraphForDisplay(
    void* owner,ID3D12Device* device,ID3D12CommandQueue* queue,const wchar_t* path,
    UINT width,UINT height) noexcept {
    if (!tail401::supportsDisplay(width,height) || !WfFgBeginNativeGraph(owner,device,queue,path))
        return FALSE;
    std::fprintf(stderr,"FG_NATIVE_BEGIN output=%ux%u\n",width,height);
    return TRUE;
}

extern "C" __declspec(dllexport) ffxReturnCode_t WINAPI WfFgDispatchNativeGraph(
    void* owner,ffxContext* context,const ffxDispatchDescHeader* desc) noexcept {
    auto& g=wfNativeGraph::graph();
    std::lock_guard<std::mutex> lock(g.guard);
    if (!owner || owner!=g.owner || g.broken || !context || !*context || !desc)
        return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    try {return g.record(context,desc);}
    catch(const std::exception& e){
        if(!g.trial.pending.load()) g.clearRecording();
        std::fprintf(stderr,"FG_NATIVE_FAILED record=%s\n",e.what());
        return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    }
}

extern "C" __declspec(dllexport) void WINAPI WfFgEndNativeGraph(void* owner) noexcept {
    auto& g=wfNativeGraph::graph();
    std::lock_guard<std::mutex> lock(g.guard);
    if (!owner || owner!=g.owner || g.broken) return;
    try {g.release();}
    catch(const std::exception& e){
        g.broken=true;
        std::fprintf(stderr,"FG_NATIVE_FAILED retire=%s\n",e.what());
    }
}
