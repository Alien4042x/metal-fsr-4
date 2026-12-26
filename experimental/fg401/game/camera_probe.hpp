#pragma once
#include "camera.hpp"
#include <windows.h>
#include <d3d12.h>
#include <wrl/client.h>
#include <atomic>
#include <map>
#include <vector>
#include <mutex>

// Opt-in observation only. Retain a bounded set of UPLOAD buffers and read
// only b6 of a draw with both exact FSR attachments on the observed queue.
// No camera is ever returned to the FG dispatcher.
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
struct Draw {
    Binding target{};
    Address address=0;
};
struct Recording {
    Root root{};
    Address address=0;
    uint64_t depth=0;
    std::array<uint64_t,8> colors{};
    unsigned w=0,h=0;
    std::vector<Draw> draws;
};
struct Upload {ComPtr<Resource> resource;UINT64 size;};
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
    const void* head=nullptr;
    bool retired=false;
    unsigned observed=0;
    std::wstring trigger;
    uint64_t serial=0,totalBytes=0;
    unsigned frames=0,signatures=0,b6=0,bindings=0,dropped=0;
    bool matched=false,incomplete=false,confirmed=false;
    const char* status="not_submitted";
    View view{};
    PFN_D3D12_CREATE_VERSIONED_ROOT_SIGNATURE_DESERIALIZER deserialize=nullptr;
};
inline std::atomic<Probe*> active{nullptr};
inline thread_local bool insideObserver=false;
inline constexpr GUID identity={0x35afa2ad,0x33b8,0x4403,{0x92,0xfa,0x33,0x76,0x89,0xf5,0xa0,0x46}};
template<typename F> inline void with(F action)noexcept{
    auto* p=active.load(std::memory_order_acquire);
    if(!p||insideObserver)return;
    insideObserver=true;
    try{
        std::lock_guard<std::mutex> lock(p->guard);
        if(active.load(std::memory_order_relaxed)==p){
            try{action(*p);}
            catch(...){active.store(nullptr);p->uploads.clear();throw;}
        }
    }catch(...){active.store(nullptr);p->log("CAMERA disabled=exception admitted=0");}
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
            if(p.head==l){
                if(!p.matched)p.incomplete=true;
                else p.retired=true; // the physical list can be reused after submit
            }
            p.records.erase(it);
        }
        else {auto old=std::move(it->second.draws);it->second={};it->second.draws=std::move(old);}
    });
}
inline Recording* record(Probe& p,List* l){
    if(p.records.size()>=512&&!p.records.count(l)){p.incomplete=true;return nullptr;}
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
        r->colors={};r->depth=0;
        if(!depth||!handles||count>r->colors.size())return;
        auto d=p.dsvs.find(depth->ptr);if(d==p.dsvs.end())return;
        r->depth=d->second;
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
        if(!r.depth||!r.w)return;
        for(auto c:r.colors)if(c){
            bool seen=false;
            for(const auto& d:r.draws)if(d.target.depth==r.depth&&d.target.motion==c&&
                d.target.width==r.w&&d.target.height==r.h&&d.address==r.address){seen=true;break;}
            if(seen)continue;
            if(r.draws.size()>=256){p.incomplete=true;return;}
            r.draws.push_back({{r.depth,c,r.w,r.h},r.address});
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
        const D3D12_VERSIONED_ROOT_SIGNATURE_DESC* version=nullptr;
        if(FAILED(parser->GetRootSignatureDescAtVersion(D3D_ROOT_SIGNATURE_VERSION_1_0,&version))||!version)return;
        const auto& desc=version->Desc_1_0;
        Root root{++p.serial,UINT_MAX};
        for(UINT i=0;i<desc.NumParameters;++i){
            const auto& param=desc.pParameters[i];
            if(param.ParameterType!=D3D12_ROOT_PARAMETER_TYPE_CBV||param.Descriptor.ShaderRegister!=6||
               param.Descriptor.RegisterSpace!=0)continue;
            if(root.slot!=UINT_MAX)return;
            root.slot=i;
        }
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
        }
    });
}
inline Address (STDMETHODCALLTYPE *originalVa)(Resource*);
inline Address STDMETHODCALLTYPE gpuAddress(Resource* r){
    const auto va=originalVa(r);
    if(va)with([&](Probe& p){
        if(p.uploads.count(va))return;
        D3D12_HEAP_PROPERTIES heap{};D3D12_HEAP_FLAGS flags{};
        if(FAILED(r->GetHeapProperties(&heap,&flags))||heap.Type!=D3D12_HEAP_TYPE_UPLOAD)return;
        const auto desc=r->GetDesc();
        if(desc.Dimension!=D3D12_RESOURCE_DIMENSION_BUFFER||desc.Width<snapshotBytes)return;
        ComPtr<Device> owner;
        if(FAILED(r->GetDevice(IID_PPV_ARGS(&owner)))||owner.Get()!=p.device)return;
        if(p.uploads.size()>=512||desc.Width>256ull*1024*1024-p.totalBytes){++p.dropped;return;}
        p.uploads.emplace(va,Upload{r,desc.Width});p.totalBytes+=desc.Width;
    });
    return va;
}
inline void resolve(Probe& p){
    const auto& f=p.frame;
    p.matched=true;
    if(!f.depth||!f.motion){p.status="missing_attachment";return;}
    Address addr=0;
    for(const auto& draw:p.pending)if(draw.target.matches(f)){
        if(!draw.address){p.status="unresolved_b6";return;}
        if(addr&&addr!=draw.address){p.status="multiple_views";return;}
        addr=draw.address;
    }
    if(!addr){p.status="no_matching_draw";return;}
    auto it=p.uploads.upper_bound(addr);
    if(it==p.uploads.begin()){p.status="missing_upload";return;}
    --it;
    const auto offset=addr-it->first;
    auto& buffer=it->second;
    if(addr%256||offset>buffer.size-snapshotBytes){p.status="out_of_range";return;}
    D3D12_RANGE read{SIZE_T(offset),SIZE_T(offset+snapshotBytes)},noWrite{};
    void* cpu=nullptr;
    if(FAILED(buffer.resource->Map(0,&read,&cpu))){p.status="map_failed";return;}
    Bytes bytes{};
    if(cpu)std::memcpy(bytes.data(),static_cast<unsigned char*>(cpu)+offset,bytes.size());
    buffer.resource->Unmap(0,&noWrite);
    if(!cpu){p.status="null_map";return;}
    p.status=reason(decode(bytes,bytes.size(),f,p.view));
}
template<class Input> inline void handoff(Queue* q,uint64_t frame,const Input& input){
    with([&](Probe& p){
        if(p.queue!=q)return;
        if(p.head){p.incomplete=true;return;}
        p.head=input.commandList;
        p.frame={frame,token(p,static_cast<Resource*>(input.depth.resource),false),
            token(p,static_cast<Resource*>(input.motionVectors.resource),false),input.renderSize.width,input.renderSize.height,
            input.cameraNear,input.cameraFar,input.cameraFovAngleVertical,bool(input.reset)};
    });
}
inline void submitted(Queue* q,UINT count,ID3D12CommandList*const* lists){
    with([&](Probe& p){
        if(q!=p.queue||!lists)return;
        for(UINT i=0;i<count;++i){
            auto it=p.records.find(lists[i]);
            if(it!=p.records.end()){
                const auto& draws=it->second.draws;
                if(p.pending.size()+draws.size()>4096)p.incomplete=true;
                else p.pending.insert(p.pending.end(),draws.begin(),draws.end());
                p.records.erase(it);
            }
            if(lists[i]&&lists[i]==p.head&&!p.retired){
                if(p.matched)p.incomplete=true;
                else resolve(p);
            }
        }
    });
}
inline void prepared(Queue* q,uint64_t id){
    with([&](Probe& p){
        if(q!=p.queue)return;
        if(!p.head||p.confirmed||id!=p.frame.frame||!p.matched)p.incomplete=true;
        else p.confirmed=true;
    });
}
inline void stop(Queue* q){
    with([&](Probe& p){
        if(q!=p.queue)return;
        active.store(nullptr);
        p.uploads.clear();
        p.log("CAMERA stopped=swap_destroy frames=%u admitted=0",p.frames);
    });
}
inline void endFrame(Queue* q){
    with([&](Probe& p){
        if(q!=p.queue)return;
        if(p.head){
            const bool valid=!p.incomplete&&p.matched&&p.confirmed&&p.view.offset;
            const bool linked=valid&&p.history.observe(p.frame,p.view);
            if(!valid)p.history={};
            if(++p.frames<=12||p.frames%30==0)
                p.log("CAMERA frame=%llu render=%ux%u status=%s prepared=%u layout=%u linked=%u admitted=0 roots=%u b6=%u bindings=%u uploads=%zu dropped=%u draws=%zu",
                      (unsigned long long)p.frame.frame,p.frame.width,p.frame.height,p.incomplete?"incomplete":p.status,
                      unsigned(p.confirmed),valid?p.view.offset:0,unsigned(linked),p.signatures,p.b6,p.bindings,p.uploads.size(),p.dropped,p.pending.size());
            if(!p.trigger.empty()&&p.frames%8==0&&GetFileAttributesW(p.trigger.c_str())!=INVALID_FILE_ATTRIBUTES){
                p.trigger.clear();p.log("CAMERA sampling=trigger frame=%llu",(unsigned long long)p.frame.frame);
            }
            if(p.trigger.empty())++p.observed;
            if(p.observed>=120||p.frames>=5000){active.store(nullptr);p.uploads.clear();p.log("CAMERA stopped=sample_limit admitted=0");}
        }else p.history={};
        p.head=nullptr;p.retired=false;p.status="not_submitted";p.matched=p.incomplete=p.confirmed=false;p.view={};p.pending.clear();p.records.clear();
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
    if(GetEnvironmentVariableA("METAL_FG401_CAMERA_PROBE",option,2)!=1||option[0]!='1')return;
    static std::once_flag once;
    try{std::call_once(once,[&]{
        static Probe p;
        p.log=log;p.device=d;p.queue=q;
        wchar_t folder[MAX_PATH]{};
        auto n=GetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",folder,MAX_PATH);
        if(n&&n<MAX_PATH)p.trigger=std::wstring(folder)+L"\\capture.trigger";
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
           !patch(resource,11,originalVa,gpuAddress)){log("CAMERA unavailable=observer admitted=0");return;}
        active.store(&p,std::memory_order_release);
        log("CAMERA installed=1 mode=observe_only admitted=0");
    });}catch(...){log("CAMERA unavailable=exception admitted=0");}
}
}
