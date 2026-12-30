#pragma once
#include "camera.hpp"
#include <windows.h>
#include <d3d12.h>
#include <wrl/client.h>
#include <atomic>
#include <map>
#include <vector>
#include <mutex>

// The KCD2 D3D12 SuperResolution_PrePass binds logical b6 as b0, space1.
// Read one bounded UPLOAD view from the draw writing this frame's FSR motion
// texture. Resolve at the upscaler, before its list can be split or reused.
namespace wfCamera401 {
using List=ID3D12GraphicsCommandList;
using Queue=ID3D12CommandQueue;
using Device=ID3D12Device;
using Resource=ID3D12Resource;
using Signature=ID3D12RootSignature;
using Handle=D3D12_CPU_DESCRIPTOR_HANDLE;
using Log=void(*)(const char*,...);
using Microsoft::WRL::ComPtr;
using Address=D3D12_GPU_VIRTUAL_ADDRESS;
struct Root {uint64_t token=0;UINT slot=UINT_MAX;};
struct Recording {
    Root root{};
    Address address=0;
    uint64_t depth=0;
    std::array<uint64_t,8> colors{};
    bool motionOnly=false;
    unsigned w=0,h=0;
    std::vector<Draw> draws;
};
struct Upload {ComPtr<Resource> resource;UINT64 size;Usage usage;bool fromMap;};
struct Probe {
    std::mutex guard;
    Log log=nullptr;
    Device* device=nullptr;
    Queue* queue=nullptr;
    std::map<const void*,Recording> records;
    std::map<SIZE_T,uint64_t> rtvs,dsvs;
    std::map<Address,Upload> uploads;
    std::vector<Draw> pending;
    History history;
    Geometry frame;
    bool live=false,started=false;
    unsigned observed=0;
    std::wstring trigger;
    uint64_t serial=0,totalBytes=0;
    unsigned frames=0,signatures=0,parsed=0,b6=0,bindings=0,dropped=0,misses=0;
    unsigned evictions=0,viewDrops=0,recordDrops=0,pendingDrops=0,projectionMisses=0;
    unsigned mapAdds=0,mapViews=0;
    bool matched=false,incomplete=false,confirmed=false;
    const char* status="not_submitted";
    View view{};
    PFN_D3D12_CREATE_VERSIONED_ROOT_SIGNATURE_DESERIALIZER deserialize=nullptr;
};
inline std::atomic<Probe*> active{nullptr};
inline std::atomic<uint64_t> generation{0};
inline thread_local bool insideObserver=false;
inline constexpr GUID identity={0x35afa2ad,0x33b8,0x4403,{0x92,0xfa,0x33,0x76,0x89,0xf5,0xa0,0x46}};
template<typename F> inline void with(F action)noexcept{
    const auto session=generation.load(std::memory_order_acquire);
    auto* p=active.load(std::memory_order_acquire);
    if(!p||insideObserver)return;
    insideObserver=true;
    try{
        std::lock_guard<std::mutex> lock(p->guard);
        if(active.load(std::memory_order_relaxed)==p && generation.load(std::memory_order_relaxed)==session){
            try{action(*p);}
            catch(...){active.store(nullptr);p->uploads.clear();p->log("CAMERA disabled=exception admitted=0");}
        }
    }catch(...){/* A stale callback must not disable the next window. */}
    insideObserver=false;
}
inline uint64_t token(Probe& p,Resource* r,bool create){
    if(!r)return 0;
    uint64_t id=0;UINT size=sizeof(id);
    if(SUCCEEDED(r->GetPrivateData(identity,&size,&id))&&size==sizeof(id))return id;
    if(!create)return 0;
    id=++p.serial;
    return SUCCEEDED(r->SetPrivateData(identity,sizeof(id),&id))?id:0;
}
inline void descriptor(Probe& p,std::map<SIZE_T,uint64_t>& table,Resource* r,Handle h){
    if(table.size()>=65536&&!table.count(h.ptr)){++p.dropped;return;}
    table[h.ptr]=token(p,r,true);
}
inline void rtv(Device* d,Resource* r,Handle h){
    with([&](Probe& p){if(d==p.device)descriptor(p,p.rtvs,r,h);});
}
inline void clear(List* l,bool reset){
    with([&](Probe& p){
        auto it=p.records.find(l);
        if(it==p.records.end())return;
        if(reset){
            p.records.erase(it);
        }
        else {auto old=std::move(it->second.draws);it->second={};it->second.draws=std::move(old);}
    });
}
inline Recording* record(Probe& p,List* l){
    if(p.records.size()>=512&&!p.records.count(l)){++p.recordDrops;p.incomplete=true;return nullptr;}
    return &p.records[l];
}
inline void viewports(List* l,UINT count,const D3D12_VIEWPORT* v){
    with([&](Probe& p){
        auto* r=record(p,l);if(!r)return;
        r->w=r->h=0;
        if(count==1&&v&&v->TopLeftX==0&&v->TopLeftY==0&&v->Width>=1&&v->Height>=1&&
           v->Width<=16384&&v->Height<=16384&&v->Width==std::floor(v->Width)&&v->Height==std::floor(v->Height)){
            r->w=unsigned(v->Width);r->h=unsigned(v->Height);
        }
    });
}
inline void targets(List* l,UINT count,const Handle* handles,WINBOOL range,const Handle* depth){
    with([&](Probe& p){
        auto* r=record(p,l);if(!r)return;
        r->colors={};r->depth=0;r->motionOnly=!depth&&count==1;
        if(!handles||count>r->colors.size())return;
        if(depth){
            auto d=p.dsvs.find(depth->ptr);if(d==p.dsvs.end())return;
            r->depth=d->second;
        }
        const auto step=range?p.device->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_RTV):0;
        for(UINT i=0;i<count;++i){
            auto a=p.rtvs.find(range?handles->ptr+SIZE_T(step)*i:handles[i].ptr);
            if(a!=p.rtvs.end())r->colors[i]=a->second;
        }
    });
}
inline void draw(List* l){
    with([&](Probe& p){
        auto it=p.records.find(l);if(it==p.records.end())return;
        auto& r=it->second;
        if((!r.depth&&!r.motionOnly)||!r.w||!r.address)return;
        for(auto c:r.colors)if(c){
            if(!remember(r.draws,{r.depth,c,r.w,r.h,r.motionOnly},r.address)){
                ++p.viewDrops;p.incomplete=true;return;
            }
        }
    });
}
inline void (STDMETHODCALLTYPE *originalDsv)(Device*,Resource*,const D3D12_DEPTH_STENCIL_VIEW_DESC*,Handle);
inline void STDMETHODCALLTYPE createDsv(Device* d,Resource* r,const D3D12_DEPTH_STENCIL_VIEW_DESC* desc,Handle h){
    originalDsv(d,r,desc,h);
    with([&](Probe& p){if(d==p.device)descriptor(p,p.dsvs,r,h);});
}
inline HRESULT (STDMETHODCALLTYPE *originalCreate)(Device*,UINT,const void*,SIZE_T,REFIID,void**);
inline HRESULT STDMETHODCALLTYPE createRoot(Device* d,UINT node,const void* bytes,SIZE_T length,REFIID iid,void** out){
    const auto hr=originalCreate(d,node,bytes,length,iid,out);
    if(SUCCEEDED(hr)&&out&&*out&&iid==__uuidof(Signature))with([&](Probe& p){
        if(p.device!=d)return;
        ++p.signatures;
        ComPtr<ID3D12VersionedRootSignatureDeserializer> parser;
        if(FAILED(p.deserialize(bytes,length,IID_PPV_ARGS(&parser))))return;
        const auto* version=parser->GetUnconvertedRootSignatureDesc();
        if(!version)return;
        ++p.parsed;
        Root root{++p.serial,UINT_MAX};
        auto lookup=[&](const auto& desc){
            for(UINT i=0;i<desc.NumParameters;++i){
                const auto& param=desc.pParameters[i];
                if(param.ParameterType!=D3D12_ROOT_PARAMETER_TYPE_CBV||param.Descriptor.ShaderRegister!=0||
                   param.Descriptor.RegisterSpace!=1||
                   (param.ShaderVisibility!=D3D12_SHADER_VISIBILITY_ALL&&
                    param.ShaderVisibility!=D3D12_SHADER_VISIBILITY_PIXEL))continue;
                if(root.slot!=UINT_MAX){root.slot=UINT_MAX;break;}
                root.slot=i;
            }
        };
        if(version->Version==D3D_ROOT_SIGNATURE_VERSION_1_0)lookup(version->Desc_1_0);
        else if(version->Version==D3D_ROOT_SIGNATURE_VERSION_1_1)lookup(version->Desc_1_1);
        if(root.slot!=UINT_MAX&&SUCCEEDED(static_cast<Signature*>(*out)->SetPrivateData(identity,sizeof(root),&root)))++p.b6;
    });
    return hr;
}
inline void (STDMETHODCALLTYPE *originalSignature)(List*,Signature*);
inline void STDMETHODCALLTYPE signature(List* l,Signature* s){
    originalSignature(l,s);
    with([&](Probe& p){
        auto* r=record(p,l);if(!r)return;
        Root root{};UINT size=sizeof(root);
        if(!s||FAILED(s->GetPrivateData(identity,&size,&root))||size!=sizeof(root))root={};
        if(!root.token||root.token!=r->root.token)r->address=0;
        r->root=root;
    });
}
inline void (STDMETHODCALLTYPE *originalCbv)(List*,UINT,Address);
inline void STDMETHODCALLTYPE cbv(List* l,UINT slot,Address va){
    originalCbv(l,slot,va);
    with([&](Probe& p){
        auto it=p.records.find(l);
        if(it!=p.records.end()&&it->second.root.token&&it->second.root.slot==slot){
            it->second.address=va;++p.bindings;
            // Engines can reuse a cached GPU address without calling
            // GetGPUVirtualAddress again. Refresh only a covering upload.
            auto upload=p.uploads.upper_bound(va);
            if(upload!=p.uploads.begin()){
                --upload;
                if(va-upload->first<=upload->second.size-snapshotBytes){
                    upload->second.usage.last=++p.serial;
                    upload->second.usage.bound=p.frames+1;
                }
            }
        }
    });
}
inline Address (STDMETHODCALLTYPE *originalVa)(Resource*);
inline void observeUpload(Probe& p,Resource* r,Address va,bool mapped){
        auto known=p.uploads.find(va);
        if(known!=p.uploads.end()&&known->second.resource.Get()==r){
            known->second.usage.last=++p.serial;
            if(mapped)known->second.usage.mapped=p.frames+1;
            else known->second.fromMap=false;
            return;
        }
        D3D12_HEAP_PROPERTIES heap{};D3D12_HEAP_FLAGS flags{};
        if(FAILED(r->GetHeapProperties(&heap,&flags))||heap.Type!=D3D12_HEAP_TYPE_UPLOAD)return;
        const auto desc=r->GetDesc();
        if(desc.Dimension!=D3D12_RESOURCE_DIMENSION_BUFFER||desc.Width<snapshotBytes)return;
        ComPtr<Device> owner;
        if(FAILED(r->GetDevice(IID_PPV_ARGS(&owner)))||owner.Get()!=p.device)return;
        constexpr UINT64 limit=256ull*1024*1024;
        if(desc.Width>limit){++p.dropped;return;}
        if(known!=p.uploads.end()){p.totalBytes-=known->second.size;p.uploads.erase(known);}
        while(p.uploads.size()>=512||desc.Width>limit-p.totalBytes){
            auto oldest=std::min_element(p.uploads.begin(),p.uploads.end(),
                [&](const auto& a,const auto& b){return a.second.usage.older(b.second.usage,p.frames);});
            p.totalBytes-=oldest->second.size;
            p.uploads.erase(oldest);++p.evictions;
        }
        Usage usage{++p.serial};
        if(mapped){usage.mapped=p.frames+1;++p.mapAdds;}
        p.uploads.emplace(va,Upload{r,desc.Width,usage,mapped});p.totalBytes+=desc.Width;
}
inline Address STDMETHODCALLTYPE gpuAddress(Resource* r){
    const auto va=originalVa(r);
    if(va)with([&](Probe& p){observeUpload(p,r,va,false);});
    return va;
}
// A cached root CBV can outlive its entry in uploads. Refresh the owned
// resource on a successful CPU map, before a later draw reuses the address.
// Never keep the caller's CPU pointer. resolve() maps a fresh, bounded range
// at handoff and its own Map call is excluded by insideObserver.
inline HRESULT (STDMETHODCALLTYPE *originalMap)(Resource*,UINT,const D3D12_RANGE*,void**);
inline HRESULT STDMETHODCALLTYPE mapUpload(Resource* r,UINT sub,const D3D12_RANGE* read,void** data){
    const HRESULT hr=originalMap(r,sub,read,data);
    if(SUCCEEDED(hr)&&sub==0&&!insideObserver)with([&](Probe& p){
        const auto desc=r->GetDesc();
        if(desc.Dimension!=D3D12_RESOURCE_DIMENSION_BUFFER||desc.Width<snapshotBytes)return;
        const auto va=originalVa(r);
        if(va)observeUpload(p,r,va,true);
    });
    return hr;
}
inline void resolve(Probe& p){
    const auto& f=p.frame;
    p.matched=true;
    if(!f.motion){p.status="missing_motion";return;}
    uint64_t addr=0;
    if(const char* error=findView(p.pending,f,addr)){p.status=error;return;}
    auto it=p.uploads.upper_bound(addr);
    if(it==p.uploads.begin()){p.status="missing_upload";return;}
    --it;
    const auto offset=addr-it->first;
    auto& buffer=it->second;
    if(addr%256){p.status="unaligned_cbv";return;}
    if(offset>=buffer.size){p.status="upload_gap";return;}
    if(offset>buffer.size-snapshotBytes){p.status="short_upload";return;}
    buffer.usage.last=++p.serial;
    D3D12_RANGE read{SIZE_T(offset),SIZE_T(offset+snapshotBytes)},noWrite{};
    void* cpu=nullptr;
    if(FAILED(buffer.resource->Map(0,&read,&cpu))){p.status="map_failed";return;}
    Bytes bytes{};
    if(cpu)std::memcpy(bytes.data(),static_cast<unsigned char*>(cpu)+offset,bytes.size());
    buffer.resource->Unmap(0,&noWrite);
    if(!cpu){p.status="null_map";return;}
    // KCD2 PrePassPS uses the 1136-byte row-packed layout (c40 = CV_ProjRatio).
    const auto result=unpack(bytes,1136,f,true,p.view);
    p.status=reason(result);
    if(result==Check::ok){
        buffer.usage.view=p.frames+1;
        if(buffer.fromMap)++p.mapViews;
    }
    if(result!=Check::ok&&(++p.projectionMisses<=3||p.projectionMisses%240==0)){
        auto value=[&](size_t off){float x;std::memcpy(&x,bytes.data()+off,sizeof(x));return double(x);};
        p.log("CAMERA_PROJECTION render=%ux%u near=%g far=%g fov=%g clip=%g,%g proj=%g,%g unjittered=%g,%g reason=%s",
              f.width,f.height,f.nearPlane,f.farPlane,f.fov,value(672),value(676),
              value(1008),value(1028),value(1072),value(1092),p.status);
    }
}
inline void collect(Probe& p,const void* list){
    auto it=p.records.find(list);
    if(it==p.records.end())return;
    const auto& draws=it->second.draws;
    if(p.pending.size()+draws.size()>4096){++p.pendingDrops;p.incomplete=true;}
    else p.pending.insert(p.pending.end(),draws.begin(),draws.end());
    p.records.erase(it);
}
template<class Input> inline bool handoff(Queue* q,uint64_t frame,Input& input){
    const bool required=wfGame401::worldCamera();
    bool accepted=false;
    with([&](Probe& p){
        if(p.queue!=q||p.started)return;
        p.started=true;
        p.frame={frame,token(p,static_cast<Resource*>(input.depth.resource),false),
            token(p,static_cast<Resource*>(input.motionVectors.resource),false),input.renderSize.width,input.renderSize.height,
            input.cameraNear,input.cameraFar,input.cameraFovAngleVertical,bool(input.reset)};
        // The current list has not necessarily been submitted. Other open
        // lists are never eligible, even if they have the right viewport.
        collect(p,input.commandList);
        p.view={};
        if(!p.incomplete)resolve(p);
        if(!p.live)return;
        if(!p.view.offset||p.incomplete){
            p.history={};
            if(++p.misses<=4||p.misses%120==0)
                p.log("CAMERA_MISS count=%u action=original reason=%s roots=%u parsed=%u cbv=%u bindings=%u motion=%u uploads=%zu dropped=%u draws=%zu evictions=%u overflow=%u,%u,%u",
                      p.misses,p.incomplete?"incomplete":p.status,p.signatures,p.parsed,p.b6,p.bindings,
                      unsigned(bool(p.frame.motion)),p.uploads.size(),p.dropped,p.pending.size(),
                      p.evictions,p.recordDrops,p.viewDrops,p.pendingDrops);
            return;
        }
        writeCamera(input,p.view);
        accepted=true;
    });
    return !required||accepted;
}
inline void submitted(Queue* q,UINT count,ID3D12CommandList*const* lists){
    with([&](Probe& p){
        if(q!=p.queue||!lists||p.started)return;
        for(UINT i=0;i<count;++i)collect(p,lists[i]);
    });
}
inline void prepared(Queue* q,uint64_t id){
    with([&](Probe& p){
        if(q!=p.queue)return;
        if(!p.started||p.confirmed||id!=p.frame.frame||!p.matched)p.incomplete=true;
        else p.confirmed=true;
    });
}
inline void stop(Queue* q){
    with([&](Probe& p){
        if(q!=p.queue)return;
        active.store(nullptr);
        p.uploads.clear();
        p.log("CAMERA_UPLOAD frames=%u misses=%u map_adds=%u map_views=%u evictions=%u",
              p.frames,p.misses,p.mapAdds,p.mapViews,p.evictions);
        p.log("CAMERA stopped=swap_destroy frames=%u admitted=0",p.frames);
    });
}
inline void endFrame(Queue* q){
    with([&](Probe& p){
        if(q!=p.queue)return;
        if(p.started){
            const bool valid=!p.incomplete&&p.matched&&p.confirmed&&p.view.offset;
            const bool linked=valid&&p.history.observe(p.frame,p.view);
            if(!valid)p.history={};
            if(++p.frames<=12||p.frames%120==0)
                p.log("CAMERA frame=%llu render=%ux%u status=%s prepared=%u layout=%u linked=%u admitted=%u roots=%u view_cbv=%u bindings=%u uploads=%zu dropped=%u draws=%zu projection=%s",
                      (unsigned long long)p.frame.frame,p.frame.width,p.frame.height,p.incomplete?"incomplete":p.status,
                      unsigned(p.confirmed),valid?p.view.offset:0,unsigned(linked),unsigned(valid&&p.live),p.signatures,p.b6,p.bindings,p.uploads.size(),p.dropped,p.pending.size(),
                      !valid?"rejected":p.view.rayProjection?"rays":"matrix");
            if(!p.trigger.empty()&&p.frames%8==0&&GetFileAttributesW(p.trigger.c_str())!=INVALID_FILE_ATTRIBUTES){
                p.trigger.clear();p.log("CAMERA sampling=trigger frame=%llu",(unsigned long long)p.frame.frame);
            }
            if(p.trigger.empty())++p.observed;
            if(!p.live&&(p.observed>=120||p.frames>=5000)){active.store(nullptr);p.uploads.clear();p.log("CAMERA stopped=sample_limit admitted=0");}
        }else p.history={};
        p.started=false;p.status="not_submitted";p.matched=p.incomplete=p.confirmed=false;p.view={};p.pending.clear();p.records.clear();
    });
}
template<class Fn> inline bool patch(void** table,UINT slot,Fn& original,Fn replacement){
    DWORD old=0,unused=0;
    if(!table[slot]||!VirtualProtect(table+slot,sizeof(void*),PAGE_READWRITE,&old))return false;
    original=reinterpret_cast<Fn>(table[slot]);
    const bool ok=InterlockedCompareExchangePointer(table+slot,reinterpret_cast<void*>(replacement),
        reinterpret_cast<void*>(original))==reinterpret_cast<void*>(original);
    return VirtualProtect(table+slot,sizeof(void*),old,&unused)&&ok;
}
inline void install(Device* d,Queue* q,Log log)noexcept{
    char option[2]{};
    if(!wfGame401::worldCamera()&&(GetEnvironmentVariableA("METAL_FG401_CAMERA_PROBE",option,2)!=1||option[0]!='1'))return;
    // The method hooks stay installed. Each swapchain gets fresh camera
    // history and bindings. Preserve the resource token counter across uses.
    static std::once_flag once;
    static Probe p;
    static void** observedDevice=nullptr;
    try{std::call_once(once,[&]{
        HMODULE module=nullptr;
        const auto proc=GetProcAddress(GetModuleHandleW(L"d3d12.dll"),"D3D12CreateVersionedRootSignatureDeserializer");
        std::memcpy(&p.deserialize,&proc,sizeof(proc));
        ComPtr<ID3D12CommandAllocator> alloc;
        ComPtr<List> list;ComPtr<Resource> buffer;
        D3D12_RESOURCE_DESC desc{};desc.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
        desc.Width=1280;desc.Height=desc.DepthOrArraySize=desc.MipLevels=desc.SampleDesc.Count=1;
        desc.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_UPLOAD;
        if(!proc||!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN|GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
              reinterpret_cast<LPCWSTR>(&install),&module)||
           FAILED(d->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,IID_PPV_ARGS(&alloc)))||
           FAILED(d->CreateCommandList(0,D3D12_COMMAND_LIST_TYPE_DIRECT,alloc.Get(),nullptr,IID_PPV_ARGS(&list)))||
           FAILED(list->Close())||FAILED(d->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,
              D3D12_RESOURCE_STATE_GENERIC_READ,nullptr,IID_PPV_ARGS(&buffer)))){
            log("CAMERA unavailable=interfaces admitted=0");return;
        }
        auto** device=*reinterpret_cast<void***>(d);
        auto** commands=*reinterpret_cast<void***>(list.Get());
        auto** resource=*reinterpret_cast<void***>(buffer.Get());
        if(!patch(device,16,originalCreate,createRoot)||!patch(device,21,originalDsv,createDsv)||
           !patch(commands,30,originalSignature,signature)||!patch(commands,38,originalCbv,cbv)||
           !patch(resource,11,originalVa,gpuAddress)||!patch(resource,8,originalMap,mapUpload)){
            log("CAMERA unavailable=observer admitted=0");return;
        }
        observedDevice=device;
    });
    if(!observedDevice || observedDevice!=*reinterpret_cast<void***>(d))return;
    std::lock_guard<std::mutex> lock(p.guard);
    if(active.load())return;
    p.log=log;p.device=d;p.queue=q;p.live=wfGame401::worldCamera();
    p.records.clear();p.rtvs.clear();p.dsvs.clear();p.uploads.clear();p.pending.clear();
    p.history={};p.frame={};p.view={};p.status="not_submitted";
    p.started=p.matched=p.incomplete=p.confirmed=false;
    p.observed=p.frames=p.signatures=p.parsed=p.b6=p.bindings=p.dropped=p.misses=0;
    p.evictions=p.viewDrops=p.recordDrops=p.pendingDrops=p.projectionMisses=p.mapAdds=p.mapViews=0;
    p.totalBytes=0;p.trigger.clear();
    wchar_t folder[MAX_PATH]{};
    auto n=GetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",folder,MAX_PATH);
    if(n&&n<MAX_PATH)p.trigger=std::wstring(folder)+L"\\capture.trigger";
    generation.fetch_add(1,std::memory_order_release);
    active.store(&p,std::memory_order_release);
    log("CAMERA installed=1 mode=%s",p.live?"live":"observe_only");
    }catch(...){log("CAMERA unavailable=exception admitted=0");}
}
}
