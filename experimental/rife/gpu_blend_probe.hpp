#pragma once
// GPU-only transport probe. Linear blending is deliberately NOT RIFE or a
// shippable frame generator; it tests whether the existing AMD FG scheduler
// accepts D3D12 compute work without a CPU readback/Metal/upload split.
#include <d3d12.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <cstdio>
#include <mutex>
#include <stdexcept>
#include <vector>

namespace gpu_blend_probe {
using Microsoft::WRL::ComPtr;
inline void require(bool value, const char* message) { if (!value) throw std::runtime_error(message); }
inline void check(HRESULT result, const char* message) { require(SUCCEEDED(result), message); }

class Generator {
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12Resource> previous, blended;
    ComPtr<ID3D12RootSignature> root;
    ComPtr<ID3D12PipelineState> pipeline;
    std::vector<ComPtr<ID3D12DescriptorHeap>> heaps;
    std::mutex mutex;
    UINT width=0, height=0;
    DXGI_FORMAT format=DXGI_FORMAT_UNKNOWN;
    uint64_t previousId=UINT64_MAX;
    unsigned pairs=0, primes=0;

    static D3D12_RESOURCE_STATES state(uint32_t flags) {
        unsigned value=0;
        if (flags&FFX_API_RESOURCE_STATE_UNORDERED_ACCESS) value|=D3D12_RESOURCE_STATE_UNORDERED_ACCESS;
        if (flags&FFX_API_RESOURCE_STATE_COMPUTE_READ) value|=D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE;
        if (flags&FFX_API_RESOURCE_STATE_PIXEL_READ) value|=D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
        if (flags&FFX_API_RESOURCE_STATE_COPY_SRC) value|=D3D12_RESOURCE_STATE_COPY_SOURCE;
        if (flags&FFX_API_RESOURCE_STATE_COPY_DEST) value|=D3D12_RESOURCE_STATE_COPY_DEST;
        if (flags&FFX_API_RESOURCE_STATE_RENDER_TARGET) value|=D3D12_RESOURCE_STATE_RENDER_TARGET;
        return D3D12_RESOURCE_STATES(value);
    }
    static void transition(ID3D12GraphicsCommandList* list, ID3D12Resource* resource,
                           D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after) {
        if (before==after) return;
        D3D12_RESOURCE_BARRIER barrier{};
        barrier.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        barrier.Transition={resource,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,before,after};
        list->ResourceBarrier(1,&barrier);
    }
    static void copy(ID3D12GraphicsCommandList* list, ID3D12Resource* source,
                     D3D12_RESOURCE_STATES sourceState, ID3D12Resource* dest,
                     D3D12_RESOURCE_STATES destState) {
        transition(list,source,sourceState,D3D12_RESOURCE_STATE_COPY_SOURCE);
        transition(list,dest,destState,D3D12_RESOURCE_STATE_COPY_DEST);
        list->CopyResource(dest,source);
        transition(list,dest,D3D12_RESOURCE_STATE_COPY_DEST,destState);
        transition(list,source,D3D12_RESOURCE_STATE_COPY_SOURCE,sourceState);
    }
    void initialize(ID3D12Resource* source) {
        auto desc=source->GetDesc();
        require(desc.Dimension==D3D12_RESOURCE_DIMENSION_TEXTURE2D && desc.DepthOrArraySize==1 &&
                desc.MipLevels==1 && desc.SampleDesc.Count==1, "blend probe source shape");
        require(desc.Format==DXGI_FORMAT_R8G8B8A8_UNORM || desc.Format==DXGI_FORMAT_B8G8R8A8_UNORM,
                "blend probe source format");
        width=UINT(desc.Width);height=desc.Height;format=desc.Format;
        D3D12_HEAP_PROPERTIES heap{};heap.Type=D3D12_HEAP_TYPE_DEFAULT;
        heap.CreationNodeMask=heap.VisibleNodeMask=1;
        desc.Flags=D3D12_RESOURCE_FLAG_NONE;
        check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,D3D12_RESOURCE_STATE_COMMON,
              nullptr,IID_PPV_ARGS(&previous)),"blend probe history");
        desc.Flags=D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,D3D12_RESOURCE_STATE_UNORDERED_ACCESS,
              nullptr,IID_PPV_ARGS(&blended)),"blend probe output");

        D3D12_DESCRIPTOR_RANGE ranges[2]{};
        ranges[0].RangeType=D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        ranges[0].NumDescriptors=2;ranges[0].BaseShaderRegister=0;
        ranges[0].OffsetInDescriptorsFromTableStart=0;
        ranges[1].RangeType=D3D12_DESCRIPTOR_RANGE_TYPE_UAV;
        ranges[1].NumDescriptors=1;ranges[1].BaseShaderRegister=0;
        ranges[1].OffsetInDescriptorsFromTableStart=2;
        D3D12_ROOT_PARAMETER parameter{};
        parameter.ParameterType=D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        parameter.DescriptorTable={2,ranges};
        parameter.ShaderVisibility=D3D12_SHADER_VISIBILITY_ALL;
        D3D12_ROOT_SIGNATURE_DESC signature{};
        signature.NumParameters=1;signature.pParameters=&parameter;
        ComPtr<ID3DBlob> serialized,errors;
        check(D3D12SerializeRootSignature(&signature,D3D_ROOT_SIGNATURE_VERSION_1,
              &serialized,&errors),"blend probe root serialize");
        check(device->CreateRootSignature(0,serialized->GetBufferPointer(),serialized->GetBufferSize(),
              IID_PPV_ARGS(&root)),"blend probe root");
        static const char shader[]=
            "Texture2D<float4> older : register(t0);\n"
            "Texture2D<float4> newer : register(t1);\n"
            "RWTexture2D<float4> result : register(u0);\n"
            "[numthreads(8,8,1)] void main(uint3 p : SV_DispatchThreadID) {\n"
            " uint w,h; newer.GetDimensions(w,h);\n"
            " if (p.x<w && p.y<h) result[p.xy]=(older[p.xy]+newer[p.xy])*0.5;\n"
            "}\n";
        ComPtr<ID3DBlob> code;errors.Reset();
        HRESULT hr=D3DCompile(shader,sizeof(shader)-1,nullptr,nullptr,nullptr,"main","cs_5_1",
                              D3DCOMPILE_ENABLE_STRICTNESS|D3DCOMPILE_WARNINGS_ARE_ERRORS|
                              D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&errors);
        if (errors) fprintf(stderr,"FG_BLEND_PROBE_SHADER %.*s\n",int(errors->GetBufferSize()),
                            static_cast<const char*>(errors->GetBufferPointer()));
        check(hr,"blend probe shader compile");
        D3D12_COMPUTE_PIPELINE_STATE_DESC pso{};
        pso.pRootSignature=root.Get();pso.CS={code->GetBufferPointer(),code->GetBufferSize()};
        check(device->CreateComputePipelineState(&pso,IID_PPV_ARGS(&pipeline)),"blend probe pipeline");
        printf("FG_BLEND_PROBE_READY width=%u height=%u format=%u diagnostic_only=1\n",
               width,height,unsigned(format));
    }
    ComPtr<ID3D12DescriptorHeap> descriptors(ID3D12Resource* current) {
        D3D12_DESCRIPTOR_HEAP_DESC desc{};
        desc.Type=D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV;desc.NumDescriptors=3;
        desc.Flags=D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE;
        ComPtr<ID3D12DescriptorHeap> heap;
        check(device->CreateDescriptorHeap(&desc,IID_PPV_ARGS(&heap)),"blend probe descriptors");
        auto handle=heap->GetCPUDescriptorHandleForHeapStart();
        const UINT step=device->GetDescriptorHandleIncrementSize(desc.Type);
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
        srv.Format=format;srv.Shader4ComponentMapping=D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        srv.ViewDimension=D3D12_SRV_DIMENSION_TEXTURE2D;srv.Texture2D.MipLevels=1;
        device->CreateShaderResourceView(previous.Get(),&srv,handle);handle.ptr+=step;
        device->CreateShaderResourceView(current,&srv,handle);handle.ptr+=step;
        D3D12_UNORDERED_ACCESS_VIEW_DESC uav{};
        uav.Format=format;uav.ViewDimension=D3D12_UAV_DIMENSION_TEXTURE2D;
        device->CreateUnorderedAccessView(blended.Get(),nullptr,&uav,handle);
        heaps.push_back(heap); // Keep descriptor memory alive through queued GPU work.
        return heap;
    }
public:
    explicit Generator(ID3D12Device* value):device(value) { require(value!=nullptr,"blend probe device"); }
    static ffxReturnCode_t callback(ffxDispatchDescFrameGeneration* params,void* user) {
        try { return static_cast<Generator*>(user)->generate(params,nullptr); }
        catch (const std::exception& e) { fprintf(stderr,"FG_BLEND_PROBE_FAIL %s\n",e.what());
            return FFX_API_RETURN_ERROR_RUNTIME_ERROR; }
    }
    static ffxReturnCode_t callbackHudless(ffxDispatchDescFrameGeneration* params,void* user,
                                           const FfxApiResource* clean) {
        try { return static_cast<Generator*>(user)->generate(params,clean); }
        catch (const std::exception& e) { fprintf(stderr,"FG_BLEND_PROBE_FAIL %s\n",e.what());
            return FFX_API_RETURN_ERROR_RUNTIME_ERROR; }
    }
    ffxReturnCode_t generate(ffxDispatchDescFrameGeneration* params,const FfxApiResource* clean) {
        std::lock_guard<std::mutex> lock(mutex);
        require(params && params->commandList && params->presentColor.resource &&
                params->numGeneratedFrames==1 && params->outputs[0].resource,"blend probe callback inputs");
        auto* list=static_cast<ID3D12GraphicsCommandList*>(params->commandList);
        auto* full=static_cast<ID3D12Resource*>(params->presentColor.resource);
        auto* output=static_cast<ID3D12Resource*>(params->outputs[0].resource);
        const auto fullState=state(params->presentColor.state);
        const auto outputState=state(params->outputs[0].state);
        auto* current=clean && clean->resource ? static_cast<ID3D12Resource*>(clean->resource) : full;
        const auto currentState=current==full ? fullState : state(clean->state);
        if (!previous) initialize(current);
        require(current->GetDesc().Format==format && output->GetDesc().Format==format,
                "blend probe stable format");
        if (params->reset || previousId==UINT64_MAX || params->frameID<=previousId) {
            copy(list,full,fullState,output,outputState);
            copy(list,current,currentState,previous.Get(),D3D12_RESOURCE_STATE_COMMON);
            previousId=params->frameID;++primes;
            if (primes<=4) printf("FG_BLEND_PROBE_PRIME frame=%llu\n",
                                  (unsigned long long)params->frameID);
            return FFX_API_RETURN_OK;
        }
        transition(list,previous.Get(),D3D12_RESOURCE_STATE_COMMON,
                   D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        transition(list,current,currentState,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        auto heap=descriptors(current);
        ID3D12DescriptorHeap* active[]={heap.Get()};
        list->SetDescriptorHeaps(1,active);
        list->SetComputeRootSignature(root.Get());list->SetPipelineState(pipeline.Get());
        list->SetComputeRootDescriptorTable(0,heap->GetGPUDescriptorHandleForHeapStart());
        list->Dispatch((width+7)/8,(height+7)/8,1);
        D3D12_RESOURCE_BARRIER uav{};uav.Type=D3D12_RESOURCE_BARRIER_TYPE_UAV;
        uav.UAV.pResource=blended.Get();list->ResourceBarrier(1,&uav);
        transition(list,blended.Get(),D3D12_RESOURCE_STATE_UNORDERED_ACCESS,
                   D3D12_RESOURCE_STATE_COPY_SOURCE);
        transition(list,output,outputState,D3D12_RESOURCE_STATE_COPY_DEST);
        list->CopyResource(output,blended.Get());
        transition(list,output,D3D12_RESOURCE_STATE_COPY_DEST,outputState);
        transition(list,blended.Get(),D3D12_RESOURCE_STATE_COPY_SOURCE,
                   D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        transition(list,previous.Get(),D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,
                   D3D12_RESOURCE_STATE_COMMON);
        transition(list,current,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,currentState);
        copy(list,current,currentState,previous.Get(),D3D12_RESOURCE_STATE_COMMON);
        previousId=params->frameID;++pairs;
        if (pairs<=4 || pairs%120==0)
            printf("FG_BLEND_PROBE_PAIR frame=%llu count=%u no_cpu_readback=1\n",
                   (unsigned long long)params->frameID,pairs);
        return FFX_API_RETURN_OK;
    }
};
}
