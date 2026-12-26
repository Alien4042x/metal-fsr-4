#pragma once
#include "fg_shader_cache.hpp"
#include <array>

// Cost experiment for the hidden cube only. D3DMetal interpolates timestamps
// within a command buffer. Measure whole buffers at several prefix lengths.
// All state changes, barriers, preparation and copies are retained. The
// truncated samples are NOT generated images or a throughput benchmark.
struct FgGroupList : ID3D12GraphicsCommandList {
 static constexpr UINT steps=196,prepareSteps=5;
 static constexpr UINT cuts[]={96,112,156,159,160,162,170,182,192,193,194,196};
 static constexpr UINT levels=sizeof(cuts)/sizeof(*cuts),frames=5+8*levels;
 static constexpr UINT frontCuts[]={7,22,25,29,55,62,66,84,87,91,96,196};
 static_assert(sizeof(frontCuts)==sizeof(cuts));
 inline static bool profileFront=false;
 static UINT limit(UINT frame){
  // Warm up on complete frames. Follow every sample with a full generation
  // to refresh history and alternate ascending and descending sweeps.
  if(frame<5||!(frame&1))return steps;
  const UINT n=(frame-5)/2;
  return (profileFront?frontCuts:cuts)[(n/levels)%2?levels-1-n%levels:n%levels];
 }
 struct Step {UINT pso,x,y,z;};
 struct Trace {std::array<Step,steps> order{};UINT count=0,prepared=0,executed=0;};
 ID3D12GraphicsCommandList* cmd;
 Trace& trace;
 UINT stop,pipeline=UINT_MAX;
 FgGroupList(ID3D12GraphicsCommandList* c,Trace& t,UINT limit=steps)
  :cmd(c),trace(t),stop(limit){}
 HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void** out) override {
  if(!out)return E_POINTER;
  if(id==__uuidof(IUnknown)||id==__uuidof(ID3D12Object)||id==__uuidof(ID3D12DeviceChild)||
     id==__uuidof(ID3D12CommandList)||id==__uuidof(ID3D12GraphicsCommandList)){
   *out=static_cast<ID3D12GraphicsCommandList*>(this);AddRef();return S_OK;
  }
  return cmd->QueryInterface(id,out);
 }
 ULONG STDMETHODCALLTYPE AddRef() override {return cmd->AddRef();}
 ULONG STDMETHODCALLTYPE Release() override {return cmd->Release();}
 void STDMETHODCALLTYPE SetPipelineState(ID3D12PipelineState* state) override {
  pipeline=metalFgShaderCache::shaderIndex(state);
  cmd->SetPipelineState(state);
 }
 void STDMETHODCALLTYPE Dispatch(UINT x,UINT y,UINT z) override {
  const UINT i=trace.count++;
  if(i<steps)trace.order[i]={pipeline,x,y,z};
  if(i<stop){cmd->Dispatch(x,y,z);++trace.executed;}
 }
 // Straight-through methods of ID3D12GraphicsCommandList and its base interfaces.
 HRESULT STDMETHODCALLTYPE GetPrivateData(REFGUID guid, UINT *data_size, void *data) override {return cmd->GetPrivateData(guid,data_size,data);}
 HRESULT STDMETHODCALLTYPE SetPrivateData(REFGUID guid, UINT data_size, const void *data) override {return cmd->SetPrivateData(guid,data_size,data);}
 HRESULT STDMETHODCALLTYPE SetPrivateDataInterface(REFGUID guid, const IUnknown *data) override {return cmd->SetPrivateDataInterface(guid,data);}
 HRESULT STDMETHODCALLTYPE SetName(const WCHAR *name) override {return cmd->SetName(name);}
 HRESULT STDMETHODCALLTYPE GetDevice(REFIID riid, void **device) override {return cmd->GetDevice(riid,device);}
 D3D12_COMMAND_LIST_TYPE STDMETHODCALLTYPE GetType() override {return cmd->GetType();}
 HRESULT STDMETHODCALLTYPE Close() override {return cmd->Close();}
 HRESULT STDMETHODCALLTYPE Reset(ID3D12CommandAllocator *allocator, ID3D12PipelineState *initial_state) override {return cmd->Reset(allocator,initial_state);}
 void STDMETHODCALLTYPE ClearState(ID3D12PipelineState *pipeline_state) override {return cmd->ClearState(pipeline_state);}
 void STDMETHODCALLTYPE DrawInstanced(UINT vertex_count_per_instance, UINT instance_count, UINT start_vertex_location, UINT start_instance_location) override {return cmd->DrawInstanced(vertex_count_per_instance,instance_count,start_vertex_location,start_instance_location);}
 void STDMETHODCALLTYPE DrawIndexedInstanced(UINT index_count_per_instance, UINT instance_count, UINT start_vertex_location, INT base_vertex_location, UINT start_instance_location) override {return cmd->DrawIndexedInstanced(index_count_per_instance,instance_count,start_vertex_location,base_vertex_location,start_instance_location);}
 void STDMETHODCALLTYPE CopyBufferRegion(ID3D12Resource *dst_buffer, UINT64 dst_offset, ID3D12Resource *src_buffer, UINT64 src_offset, UINT64 byte_count) override {return cmd->CopyBufferRegion(dst_buffer,dst_offset,src_buffer,src_offset,byte_count);}
 void STDMETHODCALLTYPE CopyTextureRegion(const D3D12_TEXTURE_COPY_LOCATION *dst, UINT dst_x, UINT dst_y, UINT dst_z, const D3D12_TEXTURE_COPY_LOCATION *src, const D3D12_BOX *src_box) override {return cmd->CopyTextureRegion(dst,dst_x,dst_y,dst_z,src,src_box);}
 void STDMETHODCALLTYPE CopyResource(ID3D12Resource *dst_resource, ID3D12Resource *src_resource) override {return cmd->CopyResource(dst_resource,src_resource);}
 void STDMETHODCALLTYPE CopyTiles(ID3D12Resource *tiled_resource, const D3D12_TILED_RESOURCE_COORDINATE *tile_region_start_coordinate, const D3D12_TILE_REGION_SIZE *tile_region_size, ID3D12Resource *buffer, UINT64 buffer_offset, D3D12_TILE_COPY_FLAGS flags) override {return cmd->CopyTiles(tiled_resource,tile_region_start_coordinate,tile_region_size,buffer,buffer_offset,flags);}
 void STDMETHODCALLTYPE ResolveSubresource(ID3D12Resource *dst_resource, UINT dst_sub_resource, ID3D12Resource *src_resource, UINT src_sub_resource, DXGI_FORMAT format) override {return cmd->ResolveSubresource(dst_resource,dst_sub_resource,src_resource,src_sub_resource,format);}
 void STDMETHODCALLTYPE IASetPrimitiveTopology(D3D12_PRIMITIVE_TOPOLOGY primitive_topology) override {return cmd->IASetPrimitiveTopology(primitive_topology);}
 void STDMETHODCALLTYPE RSSetViewports(UINT viewport_count, const D3D12_VIEWPORT *viewports) override {return cmd->RSSetViewports(viewport_count,viewports);}
 void STDMETHODCALLTYPE RSSetScissorRects(UINT rect_count, const D3D12_RECT *rects) override {return cmd->RSSetScissorRects(rect_count,rects);}
 void STDMETHODCALLTYPE OMSetBlendFactor(const FLOAT blend_factor[4]) override {return cmd->OMSetBlendFactor(blend_factor);}
 void STDMETHODCALLTYPE OMSetStencilRef(UINT stencil_ref) override {return cmd->OMSetStencilRef(stencil_ref);}
 void STDMETHODCALLTYPE ResourceBarrier(UINT barrier_count, const D3D12_RESOURCE_BARRIER *barriers) override {return cmd->ResourceBarrier(barrier_count,barriers);}
 void STDMETHODCALLTYPE ExecuteBundle(ID3D12GraphicsCommandList *command_list) override {return cmd->ExecuteBundle(command_list);}
 void STDMETHODCALLTYPE SetDescriptorHeaps(UINT heap_count, ID3D12DescriptorHeap *const *heaps) override {return cmd->SetDescriptorHeaps(heap_count,heaps);}
 void STDMETHODCALLTYPE SetComputeRootSignature(ID3D12RootSignature *root_signature) override {return cmd->SetComputeRootSignature(root_signature);}
 void STDMETHODCALLTYPE SetGraphicsRootSignature(ID3D12RootSignature *root_signature) override {return cmd->SetGraphicsRootSignature(root_signature);}
 void STDMETHODCALLTYPE SetComputeRootDescriptorTable(UINT root_parameter_index, D3D12_GPU_DESCRIPTOR_HANDLE base_descriptor) override {return cmd->SetComputeRootDescriptorTable(root_parameter_index,base_descriptor);}
 void STDMETHODCALLTYPE SetGraphicsRootDescriptorTable(UINT root_parameter_index, D3D12_GPU_DESCRIPTOR_HANDLE base_descriptor) override {return cmd->SetGraphicsRootDescriptorTable(root_parameter_index,base_descriptor);}
 void STDMETHODCALLTYPE SetComputeRoot32BitConstant(UINT root_parameter_index, UINT data, UINT dst_offset) override {return cmd->SetComputeRoot32BitConstant(root_parameter_index,data,dst_offset);}
 void STDMETHODCALLTYPE SetGraphicsRoot32BitConstant(UINT root_parameter_index, UINT data, UINT dst_offset) override {return cmd->SetGraphicsRoot32BitConstant(root_parameter_index,data,dst_offset);}
 void STDMETHODCALLTYPE SetComputeRoot32BitConstants(UINT root_parameter_index, UINT constant_count, const void *data, UINT dst_offset) override {return cmd->SetComputeRoot32BitConstants(root_parameter_index,constant_count,data,dst_offset);}
 void STDMETHODCALLTYPE SetGraphicsRoot32BitConstants(UINT root_parameter_index, UINT constant_count, const void *data, UINT dst_offset) override {return cmd->SetGraphicsRoot32BitConstants(root_parameter_index,constant_count,data,dst_offset);}
 void STDMETHODCALLTYPE SetComputeRootConstantBufferView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetComputeRootConstantBufferView(root_parameter_index,address);}
 void STDMETHODCALLTYPE SetGraphicsRootConstantBufferView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetGraphicsRootConstantBufferView(root_parameter_index,address);}
 void STDMETHODCALLTYPE SetComputeRootShaderResourceView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetComputeRootShaderResourceView(root_parameter_index,address);}
 void STDMETHODCALLTYPE SetGraphicsRootShaderResourceView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetGraphicsRootShaderResourceView(root_parameter_index,address);}
 void STDMETHODCALLTYPE SetComputeRootUnorderedAccessView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetComputeRootUnorderedAccessView(root_parameter_index,address);}
 void STDMETHODCALLTYPE SetGraphicsRootUnorderedAccessView(UINT root_parameter_index, D3D12_GPU_VIRTUAL_ADDRESS address) override {return cmd->SetGraphicsRootUnorderedAccessView(root_parameter_index,address);}
 void STDMETHODCALLTYPE IASetIndexBuffer(const D3D12_INDEX_BUFFER_VIEW *view) override {return cmd->IASetIndexBuffer(view);}
 void STDMETHODCALLTYPE IASetVertexBuffers(UINT start_slot, UINT view_count, const D3D12_VERTEX_BUFFER_VIEW *views) override {return cmd->IASetVertexBuffers(start_slot,view_count,views);}
 void STDMETHODCALLTYPE SOSetTargets(UINT start_slot, UINT view_count, const D3D12_STREAM_OUTPUT_BUFFER_VIEW *views) override {return cmd->SOSetTargets(start_slot,view_count,views);}
 void STDMETHODCALLTYPE OMSetRenderTargets(UINT render_target_descriptor_count, const D3D12_CPU_DESCRIPTOR_HANDLE *render_target_descriptors, WINBOOL single_descriptor_handle, const D3D12_CPU_DESCRIPTOR_HANDLE *depth_stencil_descriptor) override {return cmd->OMSetRenderTargets(render_target_descriptor_count,render_target_descriptors,single_descriptor_handle,depth_stencil_descriptor);}
 void STDMETHODCALLTYPE ClearDepthStencilView(D3D12_CPU_DESCRIPTOR_HANDLE dsv, D3D12_CLEAR_FLAGS flags, FLOAT depth, UINT8 stencil, UINT rect_count, const D3D12_RECT *rects) override {return cmd->ClearDepthStencilView(dsv,flags,depth,stencil,rect_count,rects);}
 void STDMETHODCALLTYPE ClearRenderTargetView(D3D12_CPU_DESCRIPTOR_HANDLE rtv, const FLOAT color[4], UINT rect_count, const D3D12_RECT *rects) override {return cmd->ClearRenderTargetView(rtv,color,rect_count,rects);}
 void STDMETHODCALLTYPE ClearUnorderedAccessViewUint(D3D12_GPU_DESCRIPTOR_HANDLE gpu_handle, D3D12_CPU_DESCRIPTOR_HANDLE cpu_handle, ID3D12Resource *resource, const UINT values[4], UINT rect_count, const D3D12_RECT *rects) override {return cmd->ClearUnorderedAccessViewUint(gpu_handle,cpu_handle,resource,values,rect_count,rects);}
 void STDMETHODCALLTYPE ClearUnorderedAccessViewFloat(D3D12_GPU_DESCRIPTOR_HANDLE gpu_handle, D3D12_CPU_DESCRIPTOR_HANDLE cpu_handle, ID3D12Resource *resource, const float values[4], UINT rect_count, const D3D12_RECT *rects) override {return cmd->ClearUnorderedAccessViewFloat(gpu_handle,cpu_handle,resource,values,rect_count,rects);}
 void STDMETHODCALLTYPE DiscardResource(ID3D12Resource *resource, const D3D12_DISCARD_REGION *region) override {return cmd->DiscardResource(resource,region);}
 void STDMETHODCALLTYPE BeginQuery(ID3D12QueryHeap *heap, D3D12_QUERY_TYPE type, UINT index) override {return cmd->BeginQuery(heap,type,index);}
 void STDMETHODCALLTYPE EndQuery(ID3D12QueryHeap *heap, D3D12_QUERY_TYPE type, UINT index) override {return cmd->EndQuery(heap,type,index);}
 void STDMETHODCALLTYPE ResolveQueryData(ID3D12QueryHeap *heap, D3D12_QUERY_TYPE type, UINT start_index, UINT query_count, ID3D12Resource *dst_buffer, UINT64 aligned_dst_buffer_offset) override {return cmd->ResolveQueryData(heap,type,start_index,query_count,dst_buffer,aligned_dst_buffer_offset);}
 void STDMETHODCALLTYPE SetPredication(ID3D12Resource *buffer, UINT64 aligned_buffer_offset, D3D12_PREDICATION_OP operation) override {return cmd->SetPredication(buffer,aligned_buffer_offset,operation);}
 void STDMETHODCALLTYPE SetMarker(UINT metadata, const void *data, UINT size) override {return cmd->SetMarker(metadata,data,size);}
 void STDMETHODCALLTYPE BeginEvent(UINT metadata, const void *data, UINT size) override {return cmd->BeginEvent(metadata,data,size);}
 void STDMETHODCALLTYPE EndEvent() override {return cmd->EndEvent();}
 void STDMETHODCALLTYPE ExecuteIndirect(ID3D12CommandSignature *command_signature, UINT max_command_count, ID3D12Resource *arg_buffer, UINT64 arg_buffer_offset, ID3D12Resource *count_buffer, UINT64 count_buffer_offset) override {return cmd->ExecuteIndirect(command_signature,max_command_count,arg_buffer,arg_buffer_offset,count_buffer,count_buffer_offset);}
};
