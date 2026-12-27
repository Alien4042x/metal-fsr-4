#pragma once
// The HWND swapchain, the ML context and their ABI headers have distinct versions.
// Query the DLL with the same device and creation descriptor as the active context.
namespace cube402 {
inline void inspectSwapchain(FrameGenerationBridge& fg,ID3D12Device* device,
                             const ffxQueryGetProviderVersion& active,IDXGISwapChain4* chain) {
    ffxQueryDescGetVersions q{};
    uint64_t n=0,ids[16]{};
    const char* names[16]{};
    q.header.type=FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
    q.device=device;
    q.createDescType=FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_FOR_HWND_DX12;
    q.outputCount=&n;
    const auto rc=fg.query(nullptr,&q.header);
    fprintf(stderr,"SWAP_LIST rc=%u count=%llu active=%016llx abi=%x\n",unsigned(rc),
            (unsigned long long)n,(unsigned long long)active.versionId,
            unsigned(FFX_FRAMEGENERATION_SWAPCHAIN_DX12_VERSION));
    if(!rc && n && n<=16){
        const auto count=n;
        q.versionIds=ids;q.versionNames=names;
        const auto result=fg.query(nullptr,&q.header);
        fprintf(stderr,"SWAP_READ rc=%u count=%llu\n",unsigned(result),(unsigned long long)n);
        if(!result && n==count)for(uint64_t i=0;i<n;++i)
            fprintf(stderr,"SWAP_OPTION id=%016llx name=%s\n",(unsigned long long)ids[i],names[i]?names[i]:"unknown");
    }
    DXGI_SWAP_CHAIN_DESC1 desc{};
    UINT maxLatency=0;
    const HRESULT ds=chain->GetDesc1(&desc),ml=chain->GetMaximumFrameLatency(&maxLatency);
    fprintf(stderr,"SWAP_LIMIT desc=%08x buffers=%u flags=%x latency_hr=%08x max=%u\n",
            unsigned(ds),desc.BufferCount,desc.Flags,unsigned(ml),maxLatency);
}
}
