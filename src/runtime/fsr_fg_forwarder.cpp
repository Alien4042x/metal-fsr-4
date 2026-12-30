#include <windows.h>
#include <d3d12.h>
#include <cstdio>
#include <mutex>
#include <string>
#include <atomic>
#include <map>
#include <memory>
#include <vector>
#include "../vendor/fsr-sdk/api/include/dx12/ffx_api_dx12.h"
#include "fsr_switches.hpp"
#include "fsr_original.hpp"
#include "fsr_native_fg_upgrade.hpp"

// Games with a standalone FG DLL bypass the FidelityFX loader entirely.
// Preserve their original context, allocator, UI callbacks and swapchain.
namespace {
std::once_flag once;
bool ready=false, trace=false;
std::unique_ptr<FsrNativeFgUpgrade> nativeFg;

PfnFfxCreateContext createFn=nullptr;PfnFfxDestroyContext destroyFn=nullptr;
PfnFfxConfigure configureFn=nullptr;PfnFfxQuery queryFn=nullptr;PfnFfxDispatch dispatchFn=nullptr;
bool initialize(){
    std::call_once(once,[]{
        HMODULE self=nullptr;wchar_t path[32768]{};
        if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,reinterpret_cast<LPCWSTR>(&initialize),&self))return;
        DWORD size=GetModuleFileNameW(self,path,32768);if(!size||size>=32768)return;
        std::wstring file(path,size);auto slash=file.find_last_of(L"\\/");if(slash==std::wstring::npos)return;
        wchar_t originalPath[32768]{};
        const auto length=GetEnvironmentVariableW(L"METAL_FSR4_ORIGINAL_FG",originalPath,ARRAYSIZE(originalPath));
        if(length>=ARRAYSIZE(originalPath))return;
        auto target=fsrSwitches::mappedOriginal(L"METAL_FSR4_ORIGINAL_FG_MAP",path);
        // DXGI may have set ORIGINAL_FG to its private SDK. The game's own
        // standalone provider must still receive its contexts and callbacks.
        bool nested=false;
        if(target.empty()&&fsrSwitches::setting(L"HEDERA_FSR4_AUTOMATIC")){
            target=fsrOriginal::resolve(file,L"amd-fg-original.dll",nested);
            if(target.empty()){fprintf(stderr,"FG_FORWARD_ORIGINAL unavailable\n");return;}
        }
        if(target.empty()&&length)target.assign(originalPath,length);
        if(target.empty())target=file.substr(0,slash+1)+L"amd-fg-original.dll";
        const bool drive=target.size()>=3&&
            ((target[0]>=L'A'&&target[0]<=L'Z')||(target[0]>=L'a'&&target[0]<=L'z'))&&
            target[1]==L':'&&(target[2]==L'\\'||target[2]==L'/');
        const bool unc=target.size()>=3&&target[0]==L'\\'&&target[1]==L'\\';
        if((!drive&&!unc)||!_wcsicmp(target.c_str(),path))return;
        auto module=LoadLibraryExW(target.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);if(!module)return;
        if(module==self){fprintf(stderr,"FG_FORWARD_ORIGINAL invalid=self\n");return;}
        createFn=reinterpret_cast<PfnFfxCreateContext>(GetProcAddress(module,"ffxCreateContext"));destroyFn=reinterpret_cast<PfnFfxDestroyContext>(GetProcAddress(module,"ffxDestroyContext"));
        configureFn=reinterpret_cast<PfnFfxConfigure>(GetProcAddress(module,"ffxConfigure"));queryFn=reinterpret_cast<PfnFfxQuery>(GetProcAddress(module,"ffxQuery"));dispatchFn=reinterpret_cast<PfnFfxDispatch>(GetProcAddress(module,"ffxDispatch"));
        ready=createFn&&destroyFn&&configureFn&&queryFn&&dispatchFn;
        if(!ready)return;
        if(!nested&&fsrSwitches::nativeFrameGeneration()){
            try { nativeFg=std::make_unique<FsrNativeFgUpgrade>(createFn,destroyFn,configureFn,queryFn,dispatchFn); }
            catch(const std::bad_alloc&) {} // The original provider is still available.
        }
        trace=fsrSwitches::setting(L"METAL_FSR4_TRACE");
        if(trace)fprintf(stderr,"FG_FORWARD ready=1 upgrade_requested=%u\n",unsigned(nativeFg!=nullptr));
    });return ready;
}
void resource(const char* role,const FfxApiResource& r){
    auto *p=static_cast<ID3D12Resource*>(r.resource);if(!p){fprintf(stderr,"FG_FORWARD_RESOURCE role=%s null=1\n",role);return;}
    const auto d=p->GetDesc();fprintf(stderr,"FG_FORWARD_RESOURCE role=%s resource=%p state=%u dxgi=%u extent=%llux%u samples=%u flags=%u\n",role,p,r.state,unsigned(d.Format),(unsigned long long)d.Width,d.Height,d.SampleDesc.Count,unsigned(d.Flags));
}
struct PresentRoute { FfxApiPresentCallbackFunc callback; void* user; ffxContext context; std::atomic<unsigned> calls{0}; };
std::mutex routesMutex;
std::map<ffxContext,std::vector<std::unique_ptr<PresentRoute>>> routes;
ffxReturnCode_t present(ffxCallbackDescFrameGenerationPresent* p,void* user){
    auto& route=*static_cast<PresentRoute*>(user);unsigned n=++route.calls;
    // Sample adjacent callbacks so an alternating generated/original pair
    // remains visible after startup, regardless of which one comes first.
    if(p&&(n<=8||n%120<2)){
        fprintf(stderr,"FG_FORWARD_PRESENT context=%p call=%u frame=%llu generated=%u command=%p\n",route.context,n,(unsigned long long)p->frameID,unsigned(p->isGeneratedFrame),p->commandList);
        resource("callback_color",p->currentBackBuffer);resource("callback_ui",p->currentUI);resource("callback_output",p->outputSwapChainBuffer);
    }
    return route.callback(p,route.user);
}
PresentRoute* routeFor(ffxContext context,FfxApiPresentCallbackFunc callback,void* user){
    std::lock_guard<std::mutex> lock(routesMutex);auto& entries=routes[context];
    for(auto& entry:entries)if(entry->callback==callback&&entry->user==user)return entry.get();
    // Keep immutable callback pairs alive until the provider destroys its context.
    auto route=std::make_unique<PresentRoute>();route->callback=callback;route->user=user;route->context=context;
    auto* result=route.get();entries.push_back(std::move(route));return result;
}
}
extern "C" __declspec(dllexport) ffxReturnCode_t ffxCreateContext(ffxContext* c,ffxCreateContextDescHeader* d,const ffxAllocationCallbacks* a) try {
    if(!initialize())return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    const auto effect=d ? d->type & FFX_API_EFFECT_MASK : 0;
    if(effect==FFX_API_EFFECT_ID_FRAMEGENERATIONSWAPCHAIN&&fsrSwitches::supportedBackend())
        fsrSwitches::adapterState(true);
    const auto rc=createFn(c,d,a);
    if(!rc&&c&&*c&&effect==FFX_API_EFFECT_ID_FRAMEGENERATION&&fsrSwitches::supportedBackend())
        fsrSwitches::adapterState(true);
    if(!rc&&nativeFg&&d){
        try { nativeFg->created(c,d,a); } catch(...) {} // The original context already exists.
    }
    if(trace)fprintf(stderr,"FG_FORWARD_CONTEXT type=%llx rc=%u context=%p\n",(unsigned long long)(d?d->type:0),rc,!rc&&c?*c:nullptr);
    return rc;
} catch(...) {return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
extern "C" __declspec(dllexport) ffxReturnCode_t ffxDestroyContext(ffxContext* c,const ffxAllocationCallbacks* a) try {
    if(!initialize())return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    if(!nativeFg)return destroyFn(c,a);
    auto context=c?*c:nullptr;
    const auto rc=nativeFg->destroyGame(c,a);
    if(!rc&&trace){std::lock_guard<std::mutex> lock(routesMutex);routes.erase(context);}
    return rc;
} catch(...) {return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
extern "C" __declspec(dllexport) ffxReturnCode_t ffxQuery(ffxContext* c,ffxQueryDescHeader* d) try {
    if(!initialize())return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    return nativeFg?nativeFg->queryGame(c,d):queryFn(c,d);
} catch(...) {return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
extern "C" __declspec(dllexport) ffxReturnCode_t ffxConfigure(ffxContext* c,const ffxConfigureDescHeader* d) try {
    if(!initialize())return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    if(!nativeFg)return configureFn(c,d);
    if(!trace)return nativeFg->configureGame(c,d);
    if(d&&d->type==FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION){
        static std::atomic<unsigned> count{0};auto n=++count;
        if(n<=8||n%120==0){auto& cfg=*reinterpret_cast<const ffxConfigureDescFrameGeneration*>(d);
            fprintf(stderr,"FG_FORWARD_CONFIG count=%u context=%p frame=%llu enabled=%u async=%u generation_callback=%p present_callback=%p swap=%p\n",n,c?*c:nullptr,(unsigned long long)cfg.frameID,unsigned(cfg.frameGenerationEnabled),unsigned(cfg.allowAsyncWorkloads),(void*)cfg.frameGenerationCallback,(void*)cfg.presentCallback,cfg.swapChain);
            resource("hudless",cfg.HUDLessColor);
        }
    }
    if(d&&d->type==FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_REGISTERUIRESOURCE_DX12){
        static std::atomic<unsigned> count{0};auto n=++count;
        if(n<=8||n%120==0){auto& ui=*reinterpret_cast<const ffxConfigureDescFrameGenerationSwapChainRegisterUiResourceDX12*>(d);
            fprintf(stderr,"FG_FORWARD_UI_REGISTER context=%p flags=%u\n",c?*c:nullptr,ui.flags);resource("registered_ui",ui.uiResource);}
    }
    if(c&&d&&d->type==FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION){
        auto copy=*reinterpret_cast<const ffxConfigureDescFrameGeneration*>(d);
        if(copy.presentCallback){
            try{copy.presentCallbackUserContext=routeFor(*c,copy.presentCallback,copy.presentCallbackUserContext);copy.presentCallback=present;return nativeFg->configureGame(c,&copy.header);}
            catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
        }
    }
    return nativeFg->configureGame(c,d);
} catch(...) {return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
extern "C" __declspec(dllexport) ffxReturnCode_t ffxDispatch(ffxContext* c,const ffxDispatchDescHeader* d) try {
    if(!initialize())return FFX_API_RETURN_ERROR_RUNTIME_ERROR;
    if(trace&&nativeFg&&d&&d->type==FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION){
        static std::atomic<unsigned> count{0};auto n=++count;
        if(n<=8||n%120==0){auto& f=*reinterpret_cast<const ffxDispatchDescFrameGeneration*>(d);
            fprintf(stderr,"FG_FORWARD_GENERATE count=%u context=%p frame=%llu command=%p outputs=%u reset=%u transfer=%u rect=%d,%d,%d,%d\n",n,c?*c:nullptr,(unsigned long long)f.frameID,f.commandList,f.numGeneratedFrames,unsigned(f.reset),f.backbufferTransferFunction,f.generationRect.left,f.generationRect.top,f.generationRect.width,f.generationRect.height);
            resource("present",f.presentColor);if(f.numGeneratedFrames)resource("output0",f.outputs[0]);
        }
    }
    return nativeFg?nativeFg->dispatchGame(c,d):dispatchFn(c,d);
} catch(...) {return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
