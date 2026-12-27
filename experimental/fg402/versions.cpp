// Use the same D3D12 device and optional AMD extension as the hidden Cube.
// Enumeration does not assert context creation or a successful dispatch.
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <cstdio>
#include <cstring>
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunknown-pragmas"
#include <framegeneration/include/ffx_framegeneration.h>
#include <framegeneration/include/dx12/ffx_api_framegeneration_dx12.h>
#include <upscalers/include/ffx_upscale.h>
#pragma clang diagnostic pop

static_assert(FFX_FRAMEGENERATION_VERSION == ((4u<<22)|2u));
static_assert(FFX_UPSCALER_VERSION == ((4u<<22)|(1u<<12)|2u));
bool list(PfnFfxQuery query,ID3D12Device* device,const char* tag, uint64_t type) {
    ffxQueryDescGetVersions desc{};
    desc.header.type=FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
    uint64_t count=0, ids[32]={};
    const char* names[32]={};
    desc.createDescType=type;
    desc.device=device;
    desc.outputCount=&count;
    auto rc=query(nullptr,&desc.header);
    if(rc || count>32){printf("ERROR %s rc=%u count=%llu\n",tag,unsigned(rc),count);return false;}
    const auto expected=count;
    if(count){
        desc.versionIds=ids;desc.versionNames=names;
        rc=query(nullptr,&desc.header);
        if(rc || count!=expected){printf("ERROR %s list=%u count=%llu\n",tag,unsigned(rc),count);return false;}
    }
    printf("PROVIDERS %s count=%llu\n",tag,count);
    for(unsigned i=0;i<count;++i){
        if(!names[i]||!names[i][0]||!ids[i])return false;
        printf("VERSION %s id=%016llx name=%s\n",tag,ids[i],names[i]);
    }
    return true;
}
int wmain(int argc, wchar_t** argv){
    if(argc!=3 && argc!=4)return 1;
    OSVERSIONINFOW os{};
    os.dwOSVersionInfoSize=sizeof(os);
    auto getVersion=reinterpret_cast<LONG(WINAPI*)(OSVERSIONINFOW*)>(GetProcAddress(GetModuleHandleW(L"ntdll.dll"),"RtlGetVersion"));
    if(!getVersion || getVersion(&os))return 9;
    printf("OS_BUILD %lu\n",os.dwBuildNumber);
    ID3D12Device* device=nullptr;
    auto hr=D3D12CreateDevice(nullptr,D3D_FEATURE_LEVEL_12_0,IID_PPV_ARGS(&device));
    if(FAILED(hr)){printf("ERROR D3D12 hr=%08lx\n",hr);return 2;}
    if(argc==4 && !LoadLibraryExW(argv[3],nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)){
        printf("ERROR adapter=%lu\n",GetLastError());return 3;
    }
    for(int i=1;i<=2;++i){
        auto module=LoadLibraryExW(argv[i],nullptr,LOAD_LIBRARY_SEARCH_APPLICATION_DIR|LOAD_LIBRARY_SEARCH_SYSTEM32);
        if(!module){printf("ERROR DLL %d=%lu\n",i,GetLastError());return 4;}
        auto query=reinterpret_cast<PfnFfxQuery>(GetProcAddress(module,"ffxQuery"));
        if(!query)return 5;
        if(i==1){
            if(!list(query,device,"FG",FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION))return 6;
            if(!list(query,device,"SWAP",FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_WRAP_DX12))return 7;
        }else if(!list(query,device,"UPSCALE",FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE))return 8;
    }
    puts("ENUM_DONE");
    device->Release();
    return 0;
}
