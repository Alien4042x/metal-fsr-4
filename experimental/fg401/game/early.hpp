#pragma once

// CPU recording only. The swapchain owns the command list, the output,
// the wait on the game queue and the actual presentation. In particular
// the UI shader reads the final backbuffer when the SDK executes the list.
namespace wfGame401 {
inline void recordEarly(Session& s,ID3D12Resource* target) {
    auto& bridge=*s.bridge;
    auto& e=s.early;
    if(!e.calibrated || e.registered || s.failed.load() || !bridge.frames ||
       !bridge.asyncWorkloads || !bridge.enabledLast || !s.ui.enabled ||
       !bench::pipeline() || s.trial.pending.load())return;
    const uint64_t id=bridge.frames-1;
    auto& p=s.prepared[id%s.prepared.size()];
    if(p.id!=id || p.reset || !p.clean || !target)return;
    std::unique_lock<std::recursive_mutex> host(bridge.hostMutex,std::try_to_lock);
    if(!host || !s.worker.tryReap(s.triplet))return;
    Microsoft::WRL::ComPtr<ID3D12Resource> back;
    if(FAILED(bridge.swap->GetBuffer(bridge.swap->GetCurrentBackBufferIndex(),IID_PPV_ARGS(&back))) ||
       back.Get()!=target)return;
    const auto start=inputUs();
    ffxDispatchDescFrameGeneration fg{};
    fg.header.type=FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION;
    fg.frameID=id;
    fg.numGeneratedFrames=1;
    fg.generationRect={0,0,int(bridge.W),int(bridge.H)};
    fg.presentColor=ffxApiGetResourceDX12(target,FFX_API_RESOURCE_STATE_PRESENT);
    fg.backbufferTransferFunction=FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB;
    fg.minMaxLuminance[0]=e.minNits;
    fg.minMaxLuminance[1]=e.maxNits;
    ffxQueryDescFrameGenerationSwapChainInterpolationTextureDX12 output{};
    output.header.type=FFX_API_QUERY_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_INTERPOLATIONTEXTURE_DX12;
    output.pOutTexture=&fg.outputs[0];
    if(bridge.query(&bridge.swapContext,&output.header) || !fg.outputs[0].resource ||
       fg.outputs[0].state!=FFX_API_RESOURCE_STATE_UNORDERED_ACCESS){
        log("EARLY_SKIP id=%llu reason=texture",id);
        e.calibrated=false;
        return;
    }
#if !defined(WF_FG_PACKED_ASSETS) || !defined(WF_FG402_CUBE)
    // This is the last optional step. A successful query registers the
    // command list with AMD. A recording error after that cannot be retried.
    ffxQueryDescFrameGenerationSwapChainInterpolationCommandListDX12 list{};
    list.header.type=FFX_API_QUERY_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_INTERPOLATIONCOMMANDLIST_DX12;
    list.pOutCommandList=&fg.commandList;
    if(bridge.query(&bridge.swapContext,&list.header) || !fg.commandList){
        log("EARLY_SKIP id=%llu reason=list",id);
        e.calibrated=false;
        return;
    }
    e.registered=true;
#endif
    e.id=id;
    e.recording=true;
    const auto rc=dispatch(&bridge.context,&fg.header);
    e.recording=false;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    if(!rc && s.failed.load() && !e.registered)return;
    need(!rc && e.registered && s.trial.pending.load(),"early dispatch failed");
#else
    need(!rc && s.trial.pending.load()==fg.commandList,"early dispatch failed");
#endif
    e.start=start;e.end=inputUs();
    ++e.recorded;
}
}
