// WineForge-Internal: fsr4/standard-ffx-provider-with-original-fallback-v1.
#include <windows.h>
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>
#include "fsr4_d3d12_context.hpp"
#include "fsr4_ffx_status.hpp"
#include "fsr_adapter_trace.hpp"
#include "fsr_native_fg_upgrade.hpp"
#include "fsr_switches.hpp"
#include "fsr_original.hpp"

namespace {
constexpr auto& versionName=wfFsr4VersionName;
struct Original {
    HMODULE module=nullptr;
    PfnFfxCreateContext create=nullptr;PfnFfxDestroyContext destroy=nullptr;PfnFfxConfigure configure=nullptr;PfnFfxQuery query=nullptr;PfnFfxDispatch dispatch=nullptr;
    std::wstring directory;bool enabled=false,upgrade31=false,ready=false,traceEnabled=false,adapterFg=false;
    std::unique_ptr<FsrNativeFgUpgrade> nativeFg;
};
Original original;
std::once_flag initialized;
struct State {
    std::mutex mutex;
    std::unique_ptr<Fsr4D3D12Context> renderer;
    WfFsr4Status status;
    bool originalNeedsReset=false;
    bool disabled=false;
    UINT upscaleFlags=0;
};
std::mutex contextsMutex;
std::unordered_map<ffxContext,std::shared_ptr<State>> contexts;
bool environment(const wchar_t* key) {wchar_t value[8]{};return GetEnvironmentVariableW(key,value,8)==1&&value[0]==L'1';}
bool initialize() {
    std::call_once(initialized,[]{
        HMODULE self=nullptr;
        if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS|GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,reinterpret_cast<LPCWSTR>(&ffxCreateContext),&self))return;
        wchar_t path[32768];const DWORD n=GetModuleFileNameW(self,path,32768);if(!n||n==32768)return;
        original.directory.assign(path,n);const auto slash=original.directory.find_last_of(L"\\/");if(slash==std::wstring::npos)return;original.directory.resize(slash+1);
        // Native-FG trial: load its admission adapter before querying providers.
        const auto fgRoute=fsrSwitches::route();
        original.adapterFg=fgRoute==fsrSwitches::FgRoute::adapter;
        if(fgRoute!=fsrSwitches::FgRoute::original&&environment(L"METAL_FG401_EXECUTE")) {
            const auto adapter=original.directory+L"amdxc64.dll";
            if(!LoadLibraryExW(adapter.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS)) {
                fprintf(stderr,"AMD401_ADAPTER_LOAD_FAILED error=%lu\n",GetLastError());return;
            }
        }
        // An external wrapper can delegate to the game's untouched loader.
        // An absolute path is required because the wrapper may live in a bottle.
        wchar_t originalPath[32768]{};
        const DWORD originalLength=GetEnvironmentVariableW(L"METAL_FSR4_ORIGINAL_LOADER",originalPath,32768);
        if(originalLength>=32768){fprintf(stderr,"FSR4_ORIGINAL_LOADER invalid=too_long\n");return;}
        const bool drivePath=originalLength>=3&&
            ((originalPath[0]>=L'A'&&originalPath[0]<=L'Z')||(originalPath[0]>=L'a'&&originalPath[0]<=L'z'))&&
            originalPath[1]==L':'&&(originalPath[2]==L'\\'||originalPath[2]==L'/');
        const bool uncPath=originalLength>=3&&originalPath[0]==L'\\'&&originalPath[1]==L'\\';
        if(originalLength&&!drivePath&&!uncPath){fprintf(stderr,"FSR4_ORIGINAL_LOADER invalid=relative_path\n");return;}
        std::wstring name=originalLength?std::wstring(originalPath,originalLength):fsrSwitches::mappedOriginal(L"METAL_FSR4_ORIGINAL_LOADER_MAP",path);
        bool nested=false;
        if(name.empty()) {
            constexpr auto alias=L"wf_original_fidelityfx_loader_dx12.dll";
            name=environment(L"HEDERA_FSR4_AUTOMATIC")?fsrOriginal::resolve(path,alias,nested):original.directory+alias;
            if(name.empty()){fprintf(stderr,"FSR4_ORIGINAL_LOADER unavailable\n");return;}
        }
        original.module=LoadLibraryExW(name.c_str(),nullptr,LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR|LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        if(!original.module||original.module==self)return;
        original.create=reinterpret_cast<PfnFfxCreateContext>(GetProcAddress(original.module,"ffxCreateContext"));
        original.destroy=reinterpret_cast<PfnFfxDestroyContext>(GetProcAddress(original.module,"ffxDestroyContext"));
        original.configure=reinterpret_cast<PfnFfxConfigure>(GetProcAddress(original.module,"ffxConfigure"));
        original.query=reinterpret_cast<PfnFfxQuery>(GetProcAddress(original.module,"ffxQuery"));
        original.dispatch=reinterpret_cast<PfnFfxDispatch>(GetProcAddress(original.module,"ffxDispatch"));
        original.ready=original.create&&original.destroy&&original.configure&&original.query&&original.dispatch;
        if(!original.ready)return;
        // Original version-name pointers must remain valid across context lifetimes.
        HMODULE pinned=nullptr;if(!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN,name.c_str(),&pinned)){original.ready=false;return;}
        if(nested){original.adapterFg=false;return;}
        const auto ini=original.directory+L"wf-fsr4.ini";
        original.enabled=fsrSwitches::upscaler(ini.c_str());
        original.upgrade31=original.enabled&&fsrSwitches::upgrade31(ini.c_str());
        original.traceEnabled=environment(L"METAL_FSR4_TRACE")||GetPrivateProfileIntW(L"FSR4",L"Trace",0,ini.c_str())==1;
        if(fgRoute==fsrSwitches::FgRoute::native)original.nativeFg=std::make_unique<FsrNativeFgUpgrade>(
            original.create,original.destroy,original.configure,original.query,original.dispatch);
        if(original.traceEnabled)traceInit(original.directory,true);
    });
    return original.ready;
}
struct Version {uint64_t id;const char* name;};
std::vector<Version> versions(void* device) {
    uint64_t count=0;ffxQueryDescGetVersions q{};q.header.type=FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
    q.createDescType=FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE;q.device=device;q.outputCount=&count;
    if(original.query(nullptr,&q.header)!=FFX_API_RETURN_OK||!count||count>128)return {};
    const auto capacity=count;std::vector<uint64_t> ids(count);std::vector<const char*> names(count);
    q.versionIds=ids.data();q.versionNames=names.data();
    if(original.query(nullptr,&q.header)!=FFX_API_RETURN_OK||count>capacity)return {};
    std::vector<Version> out;for(size_t i=0;i<count;++i)if(names[i])out.push_back({ids[i],names[i]});return out;
}
// The game's SDK cannot resolve our private ID. Let its default provider
// answer global upscaler queries, keeping the caller's descriptor chain intact.
ffxReturnCode_t queryUpscale(ffxQueryDescHeader* header) {
    ffxCreateBackendDX12Desc backend{};
    ffxCreateContextDescUpscaleVersion api{};
    ffxApiHeader* chain=nullptr;
    auto next=&chain;
    for(auto p=header->pNext;p;p=p->pNext) {
        if(p->type==FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12&&!backend.header.type) {
            backend=*reinterpret_cast<const ffxCreateBackendDX12Desc*>(p);
            *next=&backend.header;next=&backend.header.pNext;
        } else if(p->type==FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE_VERSION&&!api.header.type) {
            api=*reinterpret_cast<const ffxCreateContextDescUpscaleVersion*>(p);
            *next=&api.header;next=&api.header.pNext;
        } else {
            if(p->type!=FFX_API_DESC_TYPE_OVERRIDE_VERSION ||
               reinterpret_cast<const ffxOverrideVersion*>(p)->versionId!=wfFsr4VersionId)break;
            *next=p->pNext;
            // These queries write through the output pointers in the copy.
            auto forward=[&](auto query) {
                query=*reinterpret_cast<const decltype(query)*>(header);
                query.header.pNext=chain;
                return original.query(nullptr,&query.header);
            };
            switch(header->type) {
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GETUPSCALERATIOFROMQUALITYMODE:
                    return forward(ffxQueryDescUpscaleGetUpscaleRatioFromQualityMode{});
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GETRENDERRESOLUTIONFROMQUALITYMODE:
                    return forward(ffxQueryDescUpscaleGetRenderResolutionFromQualityMode{});
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GETJITTERPHASECOUNT:
                    return forward(ffxQueryDescUpscaleGetJitterPhaseCount{});
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GETJITTEROFFSET:
                    return forward(ffxQueryDescUpscaleGetJitterOffset{});
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GPU_MEMORY_USAGE_V2:
                    return forward(ffxQueryDescUpscaleGetGPUMemoryUsageV2{});
                case FFX_API_QUERY_DESC_TYPE_UPSCALE_GET_RESOURCE_REQUIREMENTS: {
                    auto& out=*reinterpret_cast<ffxQueryDescUpscaleGetResourceRequirements*>(header);
                    ffxQueryDescUpscaleGetResourceRequirements query{};
                    query.header={header->type,chain};
                    const auto rc=original.query(nullptr,&query.header);
                    if(rc==FFX_API_RETURN_OK) {
                        out.required_resources=query.required_resources;
                        out.optional_resources=query.optional_resources;
                    }
                    return rc;
                }
            }
            break;
        }
    }
    return original.query(nullptr,header);
}
std::shared_ptr<State> find(ffxContext* context) {
    if(!context||!*context)return {};
    std::lock_guard<std::mutex> lock(contextsMutex);auto it=contexts.find(*context);return it==contexts.end()?nullptr:it->second;
}
// Opt-in handoff to our process-local DXGI adapter; absent adapter is a no-op.
void notifyFrameGeneration(const ffxDispatchDescUpscale& input,UINT flags,bool gameUpscale=false){
    if(!original.adapterFg||fsrSwitches::route()!=fsrSwitches::FgRoute::adapter)return;
    auto module=GetModuleHandleW(L"dxgi.dll");
    using Prepare=unsigned(WINAPI*)(const ffxDispatchDescUpscale*,UINT);
    const auto name=gameUpscale?"WfFgPrepareOriginalUpscale":"WfFgPrepareUpscale";
    auto prepare=module?reinterpret_cast<Prepare>(GetProcAddress(module,name)):nullptr;
    if(prepare){auto result=prepare(&input,flags);if(result==2)throw std::runtime_error("FG adapter prepare failed");}
}
void reason(State& state,const char* text) {std::snprintf(state.status.reason,sizeof(state.status.reason),"%s",text);}

// The DXGI adapter needs depth/motion conventions even when the game keeps
// its own upscaler. Observe that context without rewriting its descriptors.
ffxReturnCode_t createOriginal(ffxContext* context,ffxCreateContextDescHeader* header,
                               const ffxAllocationCallbacks* callbacks) {
    // A combined loader can expose game-owned FG even without a separate
    // import. Yield before its provider calls back into CreateSwapChain.
    const auto effect=header->type & FFX_API_EFFECT_MASK;
    if(effect==FFX_API_EFFECT_ID_FRAMEGENERATIONSWAPCHAIN && fsrSwitches::supportedBackend())
        fsrSwitches::adapterState(true);
    const auto rc=original.create(context,header,callbacks);
    if(rc||!*context)return rc;
    if(effect==FFX_API_EFFECT_ID_FRAMEGENERATION && fsrSwitches::supportedBackend())
        fsrSwitches::adapterState(true);
    try {
        if(original.adapterFg&&header->type==FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE) {
            auto state=std::make_shared<State>();
            state->upscaleFlags=reinterpret_cast<const ffxCreateContextDescUpscale*>(header)->flags;
            reason(*state,"game upscaler with DXGI frame generation");
            std::lock_guard<std::mutex> lock(contextsMutex);
            contexts.emplace(*context,state);
        } else if(original.nativeFg) {
            original.nativeFg->created(context,header,callbacks);
        }
    } catch(const std::bad_alloc&) {
        // The game already owns a valid original context. FG is optional.
    }
    return rc;
}
}

extern "C" FFX_API_ENTRY ffxReturnCode_t ffxCreateContext(ffxContext* context,ffxCreateContextDescHeader* header,const ffxAllocationCallbacks* callbacks) {
    try {
        if(!initialize())return FFX_API_RETURN_NO_PROVIDER;
        if(!context||!header)return FFX_API_RETURN_ERROR_PARAMETER;
        // Record admission independently of dispatch counters: bypassed contexts
        // otherwise look like a loaded, but inexplicably inactive Metal path.
        if(original.traceEnabled) {
            fprintf(stderr,"FSR4_ADMISSION type=%llx enabled=%u callbacks=%u upgrade31=%u\n",
                (unsigned long long)header->type,unsigned(original.enabled),unsigned(callbacks!=nullptr),unsigned(original.upgrade31));
            unsigned n=0;for(auto p=header->pNext;p&&n<16;p=p->pNext,++n)
                fprintf(stderr,"FSR4_ADMISSION extension[%u]=%llx\n",n,(unsigned long long)p->type);
        }
        if((!original.enabled&&!original.adapterFg)||header->type!=FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE)
            return createOriginal(context,header,callbacks);
        ID3D12Device* device=nullptr;const ffxOverrideVersion* requested=nullptr;bool supportedChain=true;
        const ffxCreateContextDescUpscaleVersion* apiVersion=nullptr;
        unsigned depth=0;
        for(auto p=header->pNext;p;p=p->pNext){if(++depth>16){supportedChain=false;break;}
            if(p->type==FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12&&!device)device=reinterpret_cast<ffxCreateBackendDX12Desc*>(p)->device;
            else if(p->type==FFX_API_DESC_TYPE_OVERRIDE_VERSION&&!requested)requested=reinterpret_cast<ffxOverrideVersion*>(p);
            else if(p->type==FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE_VERSION&&!apiVersion)apiVersion=reinterpret_cast<ffxCreateContextDescUpscaleVersion*>(p);
            else supportedChain=false;}
        // Never feed an unverified backend's command list to the DXGI adapter.
        if(!supportedChain||!device){if(original.traceEnabled)fprintf(stderr,"FSR4_ADMISSION bypass=descriptor_chain supported=%u device=%u\n",unsigned(supportedChain),unsigned(device!=nullptr));return original.create(context,header,callbacks);}
        if(!original.enabled)return createOriginal(context,header,callbacks);
        const auto available=versions(device);uint64_t fallbackId=0;bool request31=false;
        for(const auto& v:available){if(!fallbackId||std::strncmp(v.name,"3.1.",4)==0)fallbackId=v.id;
            if(requested&&requested->versionId==v.id)request31=std::strncmp(v.name,"3.1.",4)==0;}
        const bool explicitOurs=requested&&requested->versionId==wfFsr4VersionId;
        const bool wantsOurs=explicitOurs||!requested||(original.upgrade31&&request31);
        if(!wantsOurs){if(original.traceEnabled)fprintf(stderr,"FSR4_ADMISSION bypass=requested_provider id=%llx available=%zu\n",(unsigned long long)(requested?requested->versionId:0),available.size());return createOriginal(context,header,callbacks);}
        if(!fallbackId)return FFX_API_RETURN_NO_PROVIDER;
        auto create=*reinterpret_cast<ffxCreateContextDescUpscale*>(header);
        ffxCreateBackendDX12Desc backend{};backend.header.type=FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12;backend.device=device;
        ffxOverrideVersion selected{};selected.header.type=FFX_API_DESC_TYPE_OVERRIDE_VERSION;
        selected.versionId=explicitOurs||!requested?fallbackId:requested->versionId;
        ffxCreateContextDescUpscaleVersion version{};if(apiVersion)version=*apiVersion;version.header.pNext=nullptr;
        selected.header.pNext=apiVersion?&version.header:nullptr;backend.header.pNext=&selected.header;create.header.pNext=&backend.header;
        // Store copied descriptors with the context: FFX requires them to outlive create.
        struct Descriptors {ffxCreateContextDescUpscale create;ffxCreateBackendDX12Desc backend;ffxOverrideVersion selected;ffxCreateContextDescUpscaleVersion version;};
        auto descriptors=std::make_shared<Descriptors>(Descriptors{create,backend,selected,version});
        descriptors->create.header.pNext=&descriptors->backend.header;descriptors->backend.header.pNext=&descriptors->selected.header;
        descriptors->selected.header.pNext=apiVersion?&descriptors->version.header:nullptr;
        // A shared owner keeps both the copied API chain and renderer alive.
        struct OwnedState:State {std::shared_ptr<Descriptors> descriptors;};
        auto state=std::make_shared<OwnedState>();state->descriptors=descriptors;state->upscaleFlags=create.flags;
        auto rc=original.create(context,&descriptors->create.header,callbacks);if(rc!=FFX_API_RETURN_OK)return rc;
        try {state->renderer=std::make_unique<Fsr4D3D12Context>(device,create,original.directory+L"dxcompiler.dll");reason(*state,"FSR4 ready; awaiting compatible dispatch");}
        catch(const std::exception& e){reason(*state,e.what());}
        try {std::lock_guard<std::mutex> lock(contextsMutex);contexts.emplace(*context,state);}
        catch(...){original.destroy(context,callbacks);throw;}
        if(original.traceEnabled)traceCreate(context,&descriptors->create.header,FFX_API_RETURN_OK);return FFX_API_RETURN_OK;
    }catch(const std::bad_alloc&){return FFX_API_RETURN_ERROR_MEMORY;}catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" FFX_API_ENTRY ffxReturnCode_t ffxDestroyContext(ffxContext* context,const ffxAllocationCallbacks* callbacks) {
    try {if(!initialize())return FFX_API_RETURN_NO_PROVIDER;auto state=find(context);if(!state)return original.nativeFg?
            original.nativeFg->destroyGame(context,callbacks):original.destroy(context,callbacks);
        std::lock_guard<std::mutex> lock(state->mutex);const auto key=*context;const auto rc=original.destroy(context,callbacks);
        if(rc==FFX_API_RETURN_OK){std::lock_guard<std::mutex> mapLock(contextsMutex);contexts.erase(key);}return rc;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" FFX_API_ENTRY ffxReturnCode_t ffxConfigure(ffxContext* context,const ffxConfigureDescHeader* header) {
    try {if(!initialize())return FFX_API_RETURN_NO_PROVIDER;auto state=find(context);
        if(!state){const auto rc=original.nativeFg?original.nativeFg->configureGame(context,header):original.configure(context,header);
            if(original.traceEnabled)traceConfigure(context,header,rc,false,false);return rc;}
        std::lock_guard<std::mutex> lock(state->mutex);const auto rc=original.configure(context,header);
        // Explicit SDK defaults do not change the original provider's semantics.
        // Keep non-default/unknown configuration on the original implementation.
        bool defaultSetting=false;
        if(header&&header->type==FFX_API_CONFIGURE_DESC_TYPE_UPSCALE_KEYVALUE&&!header->pNext){
            const auto& kv=*reinterpret_cast<const ffxConfigureDescUpscaleKeyValue*>(header);
            constexpr float defaults[]={1.0f,1.0f,1.0f,1.0f/3.0f,-1.0f/3.0f};
            if(kv.key<5&&kv.ptr&&kv.u64==0){
                float value;std::memcpy(&value,kv.ptr,sizeof(value));
                defaultSetting=value==defaults[kv.key];
            }
        }
        if(rc==FFX_API_RETURN_OK&&!defaultSetting){state->disabled=true;state->status.backend=0;reason(*state,"non-default or unknown configuration selects original provider");}
        if(original.traceEnabled)traceConfigure(context,header,rc,true,state->disabled);
        return rc;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" FFX_API_ENTRY ffxReturnCode_t ffxQuery(ffxContext* context,ffxQueryDescHeader* header) {
    try {if(!initialize())return FFX_API_RETURN_NO_PROVIDER;if(!header)return FFX_API_RETURN_ERROR_PARAMETER;
        auto state=find(context);
        if(state){std::lock_guard<std::mutex> lock(state->mutex);
            if(header->type==FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION&&state->renderer&&!state->disabled&&(state->status.backend==4||(!state->status.fsr4Dispatches&&!state->status.originalDispatches))){auto* q=reinterpret_cast<ffxQueryGetProviderVersion*>(header);q->versionId=wfFsr4VersionId;q->versionName=versionName;return FFX_API_RETURN_OK;}
            return original.query(context,header);}
        if(!context&&original.enabled&&header->type==FFX_API_QUERY_DESC_TYPE_GET_VERSIONS&&!header->pNext){
            auto* q=reinterpret_cast<ffxQueryDescGetVersions*>(header);
            if(q->createDescType!=FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE)return original.query(context,header);
            if(!q->outputCount)return FFX_API_RETURN_ERROR_PARAMETER;auto available=versions(q->device);
            if(available.empty())return original.query(context,header);
            for(const auto& v:available)if(v.id==wfFsr4VersionId)return FFX_API_RETURN_ERROR_PARAMETER;
            const uint64_t capacity=*q->outputCount,total=available.size()+1;
            if(!capacity||(!q->versionIds&&!q->versionNames)){*q->outputCount=total;return FFX_API_RETURN_OK;}
            const uint64_t count=std::min(capacity,total);
            *q->outputCount=count;
            if(q->versionIds)q->versionIds[0]=wfFsr4VersionId;if(q->versionNames)q->versionNames[0]=versionName;
            for(size_t i=1;i<count;++i){if(q->versionIds)q->versionIds[i]=available[i-1].id;if(q->versionNames)q->versionNames[i]=available[i-1].name;}return FFX_API_RETURN_OK;}
        if(!context&&original.enabled&&header->pNext&&(header->type&FFX_API_EFFECT_MASK)==FFX_API_EFFECT_ID_UPSCALE)
            return queryUpscale(header);
        return original.nativeFg?original.nativeFg->queryGame(context,header):original.query(context,header);
    }catch(const std::bad_alloc&){return FFX_API_RETURN_ERROR_MEMORY;}catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" FFX_API_ENTRY ffxReturnCode_t ffxDispatch(ffxContext* context,const ffxDispatchDescHeader* header) {
    try {if(!initialize())return FFX_API_RETURN_NO_PROVIDER;if(original.traceEnabled)traceDispatch(context,header);auto state=find(context);if(!state)return original.nativeFg?
            original.nativeFg->dispatchGame(context,header):original.dispatch(context,header);
        if(!header)return FFX_API_RETURN_ERROR_PARAMETER;std::lock_guard<std::mutex> lock(state->mutex);
        if(header->type==FFX_API_DISPATCH_DESC_TYPE_UPSCALE){const auto& request=*reinterpret_cast<const ffxDispatchDescUpscale*>(header);
            if(state->renderer&&!state->disabled){std::string why;
                if(state->renderer->dispatch(request,why)){notifyFrameGeneration(request,state->upscaleFlags);++state->status.fsr4Dispatches;state->status.backend=4;state->status.allocatedBytes=state->renderer->allocatedBytes();state->originalNeedsReset=true;reason(*state,"FSR4 dispatched");if(original.traceEnabled)traceRoute(4,state->status.fsr4Dispatches,state->status.originalDispatches,state->status.reason);return FFX_API_RETURN_OK;}
                reason(*state,why.c_str());state->renderer->invalidateHistory();}
            auto copy=request;if(state->originalNeedsReset)copy.reset=true;
            const auto& input=state->originalNeedsReset?copy:request;
            const auto rc=original.dispatch(context,&input.header);
            if(rc==FFX_API_RETURN_OK){notifyFrameGeneration(input,state->upscaleFlags,true);++state->status.originalDispatches;state->status.backend=0;state->originalNeedsReset=false;if(original.traceEnabled)traceRoute(0,state->status.fsr4Dispatches,state->status.originalDispatches,state->status.reason);}return rc;
        }
        const auto rc=original.dispatch(context,header);if(state->renderer)state->renderer->invalidateHistory();return rc;
    }catch(const std::bad_alloc&){return FFX_API_RETURN_ERROR_MEMORY;}catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" __declspec(dllexport) uint32_t wfFsr4GetContextStatus(ffxContext* context,WfFsr4Status* status) {
    try {if(!status||status->size!=sizeof(*status))return FFX_API_RETURN_ERROR_PARAMETER;auto state=find(context);if(!state)return FFX_API_RETURN_NO_PROVIDER;
        std::lock_guard<std::mutex> lock(state->mutex);*status=state->status;return FFX_API_RETURN_OK;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
// WineForge-Internal: fsr4/explicit-diagnostic-history-copy-v1.
extern "C" __declspec(dllexport) uint32_t wfFsr4RecordHistoryReadback(ffxContext* context,void* commandList,void* readback,uint32_t w,uint32_t h){
    try {auto state=find(context);if(!state)return FFX_API_RETURN_NO_PROVIDER;
        std::lock_guard<std::mutex> lock(state->mutex);
        if(state->disabled||state->status.backend!=4||!state->renderer)return FFX_API_RETURN_NO_PROVIDER;
        return state->renderer->recordHistoryReadback(static_cast<ID3D12GraphicsCommandList*>(commandList),static_cast<ID3D12Resource*>(readback),w,h)?
            FFX_API_RETURN_OK:FFX_API_RETURN_ERROR_PARAMETER;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
extern "C" __declspec(dllexport) uint32_t wfFsr4RecordTensorReadback(ffxContext* context,void* commandList,void* readback,uint32_t index,uint32_t w,uint32_t h){
    try {auto state=find(context);if(!state)return FFX_API_RETURN_NO_PROVIDER;
        std::lock_guard<std::mutex> lock(state->mutex);
        if(state->disabled||state->status.backend!=4||!state->renderer)return FFX_API_RETURN_NO_PROVIDER;
        return state->renderer->recordTensorReadback(static_cast<ID3D12GraphicsCommandList*>(commandList),static_cast<ID3D12Resource*>(readback),index,w,h)?
            FFX_API_RETURN_OK:FFX_API_RETURN_ERROR_PARAMETER;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}

#ifdef WF_FSR4_GPU_PROFILE
extern "C" __declspec(dllexport) uint32_t wfFsr4SetProfileHeap(ffxContext* context,void* heap){
    try{auto state=find(context);if(!state)return FFX_API_RETURN_NO_PROVIDER;std::lock_guard<std::mutex> lock(state->mutex);
        return state->renderer&&state->renderer->setProfileHeap(static_cast<ID3D12QueryHeap*>(heap))?FFX_API_RETURN_OK:FFX_API_RETURN_ERROR_PARAMETER;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
#endif

#ifdef WF_FSR4_GPU_PROFILE
extern "C" __declspec(dllexport) uint32_t wfFsr4SetAmplification(ffxContext* context,unsigned group,unsigned count){
    try{auto state=find(context);if(!state)return FFX_API_RETURN_NO_PROVIDER;std::lock_guard<std::mutex> lock(state->mutex);
        return state->renderer&&state->renderer->setAmplification(group,count)?FFX_API_RETURN_OK:FFX_API_RETURN_ERROR_PARAMETER;
    }catch(...){return FFX_API_RETURN_ERROR_RUNTIME_ERROR;}
}
#endif
