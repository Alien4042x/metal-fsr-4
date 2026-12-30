#pragma once
#include "group_list.hpp"
#include "tail/abi.hpp"
#include <map>
#include <wrl/client.h>

// Single-context hidden probe. D3D12 has no reverse lookup from a root GPU
// address or a shader-visible descriptor to its buffer. Observe the device's
// upload allocations and raw views only when this capture is requested.
struct FgCapture176 {
 using Buffer=Microsoft::WRL::ComPtr<ID3D12Resource>;
 struct Slice {Buffer buffer; UINT64 offset=0,bytes=0;};
 struct View {Slice slice; bool uav=false;};
 static constexpr UINT frame=4,step=181,first=173,constantBytes=1472;
 static bool same(const Slice& a,const Slice& b){
  return a.buffer.Get()==b.buffer.Get()&&a.offset==b.offset&&a.bytes==b.bytes;
 }
 FgGroupList::Trace trace{};
 std::mutex guard;
 std::map<SIZE_T,View> views;
 std::map<UINT64,Slice> uploads;
 ID3D12Device* device=nullptr;
 UINT increment=0;
 Slice before,pre176,after,weights,boundScratch,boundWeights;
 std::array<Slice,step-first+1> constants;
 std::array<bool,step-first+1> hasWeights{};
 bool range=false;
 UINT copied=0;
 // Only the opt-in hidden cube requests a CPU-visible backing for its raw UAV.
 UINT64 directBytes=0,directBacking=0;
 Buffer direct;
 inline static FgCapture176* active=nullptr;
#ifdef WF_FG401_GAME
 // The game creates many unrelated allocations and transient descriptors.
 // Only retain bindings made by our explicit provider calls.
 inline static thread_local bool inProvider=false;
 struct ProviderScope {
  bool saved=inProvider;
  ProviderScope(){inProvider=true;}
  ~ProviderScope(){inProvider=saved;}
 };
#endif
 using Srv=void(STDMETHODCALLTYPE*)(ID3D12Device*,ID3D12Resource*,const D3D12_SHADER_RESOURCE_VIEW_DESC*,D3D12_CPU_DESCRIPTOR_HANDLE);
 using Uav=void(STDMETHODCALLTYPE*)(ID3D12Device*,ID3D12Resource*,ID3D12Resource*,const D3D12_UNORDERED_ACCESS_VIEW_DESC*,D3D12_CPU_DESCRIPTOR_HANDLE);
 using Copy=void(STDMETHODCALLTYPE*)(ID3D12Device*,UINT,D3D12_CPU_DESCRIPTOR_HANDLE,D3D12_CPU_DESCRIPTOR_HANDLE,D3D12_DESCRIPTOR_HEAP_TYPE);
 using Create=HRESULT(STDMETHODCALLTYPE*)(ID3D12Device*,const D3D12_HEAP_PROPERTIES*,D3D12_HEAP_FLAGS,const D3D12_RESOURCE_DESC*,D3D12_RESOURCE_STATES,const D3D12_CLEAR_VALUE*,REFIID,void**);
 Srv oldSrv=nullptr;
 Uav oldUav=nullptr;
 Copy oldCopy=nullptr;
 Create oldCreate=nullptr;
 void view(SIZE_T handle,ID3D12Resource* resource,bool uav,UINT64 first,UINT count){
  std::lock_guard<std::mutex> lock(guard);
  if(!resource||!count){views.erase(handle);return;}
  views[handle]={{resource,first*4,UINT64(count)*4},uav};
 }
 static void STDMETHODCALLTYPE srv(ID3D12Device* d,ID3D12Resource* r,const D3D12_SHADER_RESOURCE_VIEW_DESC* v,D3D12_CPU_DESCRIPTOR_HANDLE h){
  active->oldSrv(d,r,v,h);
#ifdef WF_FG401_GAME
  if(!inProvider)return;
#endif
  if(d!=active->device)return;
  bool raw=v&&v->ViewDimension==D3D12_SRV_DIMENSION_BUFFER&&v->Buffer.Flags==D3D12_BUFFER_SRV_FLAG_RAW;
  active->view(h.ptr,r,false,raw?v->Buffer.FirstElement:0,raw?v->Buffer.NumElements:0);
 }
 static void STDMETHODCALLTYPE uav(ID3D12Device* d,ID3D12Resource* r,ID3D12Resource* counter,const D3D12_UNORDERED_ACCESS_VIEW_DESC* v,D3D12_CPU_DESCRIPTOR_HANDLE h){
  active->oldUav(d,r,counter,v,h);
#ifdef WF_FG401_GAME
  if(!inProvider)return;
#endif
  if(d!=active->device)return;
  bool raw=v&&v->ViewDimension==D3D12_UAV_DIMENSION_BUFFER&&v->Buffer.Flags==D3D12_BUFFER_UAV_FLAG_RAW;
  active->view(h.ptr,r,true,raw?v->Buffer.FirstElement:0,raw?v->Buffer.NumElements:0);
 }
 static void STDMETHODCALLTYPE copy(ID3D12Device* d,UINT count,D3D12_CPU_DESCRIPTOR_HANDLE dst,D3D12_CPU_DESCRIPTOR_HANDLE src,D3D12_DESCRIPTOR_HEAP_TYPE type){
  auto& s=*active;
  s.oldCopy(d,count,dst,src,type);
#ifdef WF_FG401_GAME
  if(!inProvider)return;
#endif
  if(d!=s.device||type!=D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV)return;
  std::lock_guard<std::mutex> lock(s.guard);
  for(UINT i=0;i<count;++i){
   const SIZE_T offset=SIZE_T(i)*s.increment;
   auto it=s.views.find(src.ptr+offset);
   if(it!=s.views.end())s.views[dst.ptr+offset]=it->second;
   else s.views.erase(dst.ptr+offset);
  }
 }
 static HRESULT STDMETHODCALLTYPE create(ID3D12Device* d,const D3D12_HEAP_PROPERTIES* heap,D3D12_HEAP_FLAGS flags,const D3D12_RESOURCE_DESC* desc,D3D12_RESOURCE_STATES state,const D3D12_CLEAR_VALUE* clear,REFIID iid,void** out){
  auto& s=*active;
#ifdef WF_FG401_GAME
  if(!inProvider)return s.oldCreate(d,heap,flags,desc,state,clear,iid,out);
#endif
  if(s.directBytes && d==s.device && heap && desc && desc->Width==s.directBytes &&
     desc->Dimension==D3D12_RESOURCE_DIMENSION_BUFFER && desc->Flags==D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS &&
     heap->Type==D3D12_HEAP_TYPE_DEFAULT && flags==D3D12_HEAP_FLAG_NONE && state==D3D12_RESOURCE_STATE_COMMON &&
     !clear && out && iid==__uuidof(ID3D12Resource)){
   std::lock_guard<std::mutex> lock(s.guard);
   if(s.direct || s.directBacking<s.directBytes)return E_UNEXPECTED;
   auto h=*heap;
   h.Type=D3D12_HEAP_TYPE_CUSTOM;
   h.CPUPageProperty=D3D12_CPU_PAGE_PROPERTY_WRITE_BACK;
   h.MemoryPoolPreference=D3D12_MEMORY_POOL_L0;
   auto physical=*desc;
   physical.Width=s.directBacking;
   HRESULT status=s.oldCreate(d,&h,flags,&physical,state,clear,iid,out);
   if(SUCCEEDED(status) && *out)s.direct=static_cast<ID3D12Resource*>(*out);
   return status;
  }
  HRESULT hr=s.oldCreate(d,heap,flags,desc,state,clear,iid,out);
  if(d==s.device&&SUCCEEDED(hr)&&out&&*out&&heap&&heap->Type==D3D12_HEAP_TYPE_UPLOAD&&
     desc&&desc->Dimension==D3D12_RESOURCE_DIMENSION_BUFFER&&desc->Width>=constantBytes&&
     state==D3D12_RESOURCE_STATE_GENERIC_READ&&iid==__uuidof(ID3D12Resource)){
   auto* r=static_cast<ID3D12Resource*>(*out);
   const UINT64 gpu=r->GetGPUVirtualAddress();
   std::lock_guard<std::mutex> lock(s.guard);
   if(gpu)s.uploads[gpu]={r,0,desc->Width};
  }
  return hr;
 }
 template<class T> void observe(unsigned slot,T& previous,T replacement){
  auto** entry=metalFgShaderCache::hookedTable+slot;
  DWORD old=0,unused=0;
  need(*entry&&VirtualProtect(entry,sizeof(void*),PAGE_READWRITE,&old),"capture176 device method");
  previous=reinterpret_cast<T>(*entry);
  *entry=reinterpret_cast<void*>(replacement);
  need(VirtualProtect(entry,sizeof(void*),old,&unused),"capture176 device protection");
 }
 void install(ID3D12Device* d){
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
  if(active==this){
   auto** table=*reinterpret_cast<void***>(d);
   need(table==metalFgShaderCache::hookedTable && table[18]==reinterpret_cast<void*>(&srv) &&
        table[19]==reinterpret_cast<void*>(&uav) && table[24]==reinterpret_cast<void*>(&copy) &&
        table[27]==reinterpret_cast<void*>(&create),"FG device observer changed");
   device=d;increment=d->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV);
   need(increment!=0,"capture176 descriptor stride");
   return;
  }
#endif
  need(!active&&metalFgShaderCache::hookedTable==*reinterpret_cast<void***>(d),"capture176 device");
  device=d;increment=d->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV);
  need(increment!=0,"capture176 descriptor stride");
  active=this;
  observe(18,oldSrv,srv);observe(19,oldUav,uav);observe(24,oldCopy,copy);observe(27,oldCreate,create);
 }
 bool resolve(ID3D12DescriptorHeap* heap,UINT64 tables[2],UINT64 cbv,bool odd,Slice& scratch,Slice& initializer,Slice& cb){
  if(!heap||!cbv)return false;
  const auto base=heap->GetGPUDescriptorHandleForHeapStart().ptr;
  const auto cpu=heap->GetCPUDescriptorHandleForHeapStart().ptr;
  const auto size=UINT64(heap->GetDesc().NumDescriptors)*increment;
  std::lock_guard<std::mutex> lock(guard);
  for(UINT i=0;i<2;++i){
   if(odd&&!tables[i])continue;
   const UINT64 delta=tables[i]-base;
   if(delta>=size||delta%increment)return false;
   auto it=views.find(cpu+delta);
   if(it==views.end())return false;
   const View& v=it->second;
   const auto width=v.slice.buffer->GetDesc().Width;
   if(v.slice.offset>width||v.slice.bytes>width-v.slice.offset)return false;
   (v.uav?scratch:initializer)=v.slice;
  }
  auto it=uploads.upper_bound(cbv);
  if(it==uploads.begin())return false;
  --it;
  const UINT64 offset=cbv-it->first;
  if(offset>it->second.bytes-constantBytes||offset%256)return false;
  cb={it->second.buffer,offset,constantBytes};
  return scratch.buffer&&scratch.bytes==tail401::scratchSize&&
         (initializer.buffer?initializer.bytes==tail401::weightsSize:odd);
 }
 bool allocate(Slice& dst,UINT64 bytes){
  D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_READBACK;
  D3D12_RESOURCE_DESC b{};b.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
  b.Width=bytes;b.Height=b.DepthOrArraySize=b.MipLevels=b.SampleDesc.Count=1;
  b.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
  dst.bytes=bytes;
  return SUCCEEDED(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&b,D3D12_RESOURCE_STATE_COPY_DEST,
                   nullptr,IID_PPV_ARGS(dst.buffer.GetAddressOf())));
 }
 static void read(ID3D12GraphicsCommandList* cmd,const Slice& src,const Slice& dst,D3D12_RESOURCE_STATES state){
  D3D12_RESOURCE_BARRIER b{};
  b.Transition={src.buffer.Get(),D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,state,D3D12_RESOURCE_STATE_COPY_SOURCE};
  if(!(state&D3D12_RESOURCE_STATE_COPY_SOURCE))cmd->ResourceBarrier(1,&b);
  cmd->CopyBufferRegion(dst.buffer.Get(),0,src.buffer.Get(),src.offset,src.bytes);
  std::swap(b.Transition.StateBefore,b.Transition.StateAfter);
  if(!(state&D3D12_RESOURCE_STATE_COPY_SOURCE))cmd->ResourceBarrier(1,&b);
 }
 struct List final : FgGroupList {
  FgCapture176& owner;
  ID3D12DescriptorHeap* heap=nullptr;
  // The odd shaders use u0 and b1 only. Accept a compact root signature
  // or the common layout with an additional t0 table. Resolve by view type.
  UINT64 tables[2]{},cbv=0;
  List(ID3D12GraphicsCommandList* c,FgCapture176& s):FgGroupList(c,s.trace,UINT_MAX),owner(s){}
  void STDMETHODCALLTYPE SetDescriptorHeaps(UINT count,ID3D12DescriptorHeap*const* heaps) override {
   heap=nullptr;
   for(UINT i=0;i<count;++i)if(heaps[i]->GetDesc().Type==D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV)heap=heaps[i];
   FgGroupList::SetDescriptorHeaps(count,heaps);
  }
  void STDMETHODCALLTYPE SetComputeRootSignature(ID3D12RootSignature* signature) override {
   tables[0]=tables[1]=cbv=0;
   FgGroupList::SetComputeRootSignature(signature);
  }
  void STDMETHODCALLTYPE SetComputeRootDescriptorTable(UINT root,D3D12_GPU_DESCRIPTOR_HANDLE handle) override {
   if(root<2)tables[root]=handle.ptr;
   FgGroupList::SetComputeRootDescriptorTable(root,handle);
  }
  void STDMETHODCALLTYPE SetComputeRootConstantBufferView(UINT root,UINT64 address) override {
   if(root==1||root==2)cbv=address;
   FgGroupList::SetComputeRootConstantBufferView(root,address);
  }
  void STDMETHODCALLTYPE Dispatch(UINT x,UINT y,UINT z) override {
   auto& s=owner;
   const UINT begin=s.range?first:step;
   const UINT index=trace.count;
   if(index<begin||index>step)return FgGroupList::Dispatch(x,y,z);
   const bool odd=pipeline%2;
   const UINT i=index-first;
   Slice scratch,initializer,cb;
   if(index!=begin+s.copied||pipeline!=168+i||x!=(odd?112u:14u)||y!=(odd?1u:90u)||z!=1||
      !s.resolve(heap,tables,cbv,odd,scratch,initializer,cb)){
    printf("FG401_BINDING_ERROR step=%u pso=%u grid=%u,%u,%u heap=%d tables=%d,%d cbv=%d scratch=%llu weights=%llu\n",
           index,pipeline,x,y,z,!!heap,!!tables[0],!!tables[1],!!cbv,scratch.bytes,initializer.bytes);
    return FgGroupList::Dispatch(x,y,z);
   }
   if(index==begin){
    s.boundScratch=scratch;s.boundWeights=initializer;
    need(s.allocate(s.before,scratch.bytes)&&s.allocate(s.after,scratch.bytes)&&
         s.allocate(s.weights,initializer.bytes)&&(!s.range||s.allocate(s.pre176,scratch.bytes)),
         "capture buffer allocation");
    read(cmd,initializer,s.weights,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    read(cmd,scratch,s.before,D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
   }
   need(same(scratch,s.boundScratch)&&(!initializer.buffer||same(initializer,s.boundWeights)),
        "changed capture buffer or view");
   s.hasWeights[i]=!!initializer.buffer;
   need(s.allocate(s.constants[i],cb.bytes),"capture b1 allocation");
   read(cmd,cb,s.constants[i],D3D12_RESOURCE_STATE_GENERIC_READ);
   if(s.range&&index==step)read(cmd,scratch,s.pre176,D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
   FgGroupList::Dispatch(x,y,z);
   if(index==step)read(cmd,scratch,s.after,D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
   ++s.copied;
  }
 };
 void save(const std::wstring& base){
  need(copied==(range?step-first+1:1)&&trace.prepared==FgGroupList::prepareSteps&&trace.count==FgGroupList::steps&&
       trace.executed==trace.count,"capture176 incomplete graph or unresolved bindings");
  auto write=[&](const Slice& src,const wchar_t* name){
   void* ptr=nullptr;
   check(src.buffer->Map(0,nullptr,&ptr),"capture176 readback");
   auto* f=_wfopen((base+L"\\"+name).c_str(),L"wbx");
   bool ok=f&&fwrite(ptr,1,src.bytes,f)==src.bytes;
   if(f)ok=fclose(f)==0&&ok;
   D3D12_RANGE empty{0,0};src.buffer->Unmap(0,&empty);
   need(ok,"capture176 write");
  };
  write(before,L"u0-before.bin");write(after,L"u0-after.bin");
  write(weights,L"t0.bin");
  if(range){
   write(pre176,L"u0-pre176.bin");
   for(UINT n=first;n<=step;++n){
    const auto& d=trace.order[n];
    const UINT i=n-first;
    write(constants[i],(L"b1-"+std::to_wstring(d.pso)+L".bin").c_str());
    printf("FG401_CAPTURE frame=%u step=%u pso=%u grid=%u,%u,%u executed=%u u0=%llu t0=%llu b1=%llu same_views=1\n",
           frame,n,d.pso,d.x,d.y,d.z,trace.executed,before.bytes,hasWeights[i]?weights.bytes:0,constants[i].bytes);
   }
   return;
  }
  write(constants.back(),L"b1.bin");
  const auto& d=trace.order[step];
  printf("FG401_CAPTURE frame=%u step=%u pso=%u grid=%u,%u,%u executed=%u u0=%llu t0=%llu b1=%llu\n",
         frame,step,d.pso,d.x,d.y,d.z,trace.executed,before.bytes,weights.bytes,constants.back().bytes);
 }
};
