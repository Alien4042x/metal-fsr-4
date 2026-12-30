#pragma once
#include <d3dcompiler.h>
#include "extent.hpp"

// HUDLessColor is compared against presentColor by the FG provider. KCD2
// still changes scene pixels after the pre-UI copy. Match small differences
// and local contrast changes in the reference only. Both inputs stay intact.
namespace wfGame401 {
struct UiReference {
    template<class T> using Ptr=Microsoft::WRL::ComPtr<T>;
    Ptr<ID3D12RootSignature> root;
    Ptr<ID3D12PipelineState> pso;
    struct Slot {
        Ptr<ID3D12Resource> image;
        Ptr<ID3D12DescriptorHeap> heap;
    } slots[2];
    bool enabled=false;

    void init(ID3D12Device* device,const DXGI_SWAP_CHAIN_DESC1& desc){
        char flag[2]{};
        if(GetEnvironmentVariableA("METAL_FG401_UI_CORRECTION",flag,2)!=1||flag[0]!='1')return;
        if(!extent::display(desc.Width,desc.Height)||desc.Format!=DXGI_FORMAT_R8G8B8A8_UNORM)return;
        static constexpr char shader[]=R"(
Texture2D<float4> clean : register(t0);
Texture2D<float4> present : register(t1);
RWTexture2D<float4> reference : register(u0);
float peak(float3 c) { return max(c.r,max(c.g,c.b)); }
// Same-sign changes in adjacent pixels are evidence of an overlay.
float support(int2 q, float3 nearColor, float3 direction) {
    float3 delta=present.Load(int3(q,0)).rgb-nearColor;
    return peak(delta*direction) > 16.5/255.0 ? 1.0 : 0.0;
}
[numthreads(8,8,1)]
void cs(uint3 p:SV_DispatchThreadID) {
    uint width,height;
    clean.GetDimensions(width,height);
    if(p.x>=width||p.y>=height)return;
    int2 last=int2(width-1,height-1);
    const float tolerance=6.5/255.0;
    int2 at=int2(p.xy);
    float4 a=clean.Load(int3(at,0)), b=present.Load(int3(at,0));
    float3 delta=b.rgb-a.rgb;
    bool ui=peak(abs(delta))>tolerance;
    [branch] if(ui) {
        int2 l=max(at-int2(1,0),0), r=min(at+int2(1,0),last);
        int2 u=max(at-int2(0,1),0), v=min(at+int2(0,1),last);
        float3 L=clean.Load(int3(l,0)).rgb, R=clean.Load(int3(r,0)).rgb;
        float3 U=clean.Load(int3(u,0)).rgb, V=clean.Load(int3(v,0)).rgb;
        // Sharpening pushes the centre away from its neighbours. Only
        // accept a change with the right sign and bounded size per channel.
        float3 dir=sign(delta);
        float3 edge=4.0*a.rgb-L-R-U-V;
        float3 residual=abs(delta)-0.5*max(dir*edge,0.0);
        if(peak(residual)<tolerance) {
            float votes=support(l,L,dir)+support(r,R,dir)+support(u,U,dir)+support(v,V,dir);
            ui=votes>=3.0;
        }
    }
    reference[p.xy]=ui ? a : b;
})";
        Ptr<ID3DBlob> code,msg,blob;
        HRESULT hr=D3DCompile(shader,sizeof(shader)-1,"ui_reference",nullptr,nullptr,"cs","cs_5_0",
                              D3DCOMPILE_OPTIMIZATION_LEVEL3,0,&code,&msg);
        if(FAILED(hr)&&msg)log("UI_REFERENCE compiler=%.240s",static_cast<const char*>(msg->GetBufferPointer()));
        check(hr,"UI reference compile");
        D3D12_DESCRIPTOR_RANGE ranges[]={{D3D12_DESCRIPTOR_RANGE_TYPE_SRV,2,0,0,0},
                                         {D3D12_DESCRIPTOR_RANGE_TYPE_UAV,1,0,0,2}};
        D3D12_ROOT_PARAMETER param{};
        param.ParameterType=D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        param.DescriptorTable={2,ranges};
        D3D12_ROOT_SIGNATURE_DESC rd{1,&param,0,nullptr,D3D12_ROOT_SIGNATURE_FLAG_NONE};
        check(D3D12SerializeRootSignature(&rd,D3D_ROOT_SIGNATURE_VERSION_1,&blob,nullptr),"UI reference signature");
        check(device->CreateRootSignature(0,blob->GetBufferPointer(),blob->GetBufferSize(),IID_PPV_ARGS(&root)),"UI reference root");
        D3D12_COMPUTE_PIPELINE_STATE_DESC pd{};
        pd.pRootSignature=root.Get();
        pd.CS={code->GetBufferPointer(),code->GetBufferSize()};
        check(device->CreateComputePipelineState(&pd,IID_PPV_ARGS(&pso)),"UI reference PSO");
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type=D3D12_HEAP_TYPE_DEFAULT;
        D3D12_RESOURCE_DESC tex{};
        tex.Dimension=D3D12_RESOURCE_DIMENSION_TEXTURE2D;
        tex.Width=desc.Width;tex.Height=desc.Height;
        tex.DepthOrArraySize=tex.MipLevels=tex.SampleDesc.Count=1;
        tex.Format=desc.Format;tex.Flags=D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        D3D12_DESCRIPTOR_HEAP_DESC hd{D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV,3,D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE,0};
        for(auto& slot:slots){
            check(device->CreateDescriptorHeap(&hd,IID_PPV_ARGS(&slot.heap)),"UI reference descriptors");
            check(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&tex,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,
                  nullptr,IID_PPV_ARGS(&slot.image)),"UI reference texture");
        }
        enabled=true;
        log("UI_REFERENCE enabled=1 threshold=6 contrast=1 slots=2");
    }

    // Configure selects the buffer by frame ID. The SDK reads it only at
    // Generate, after we have both inputs and the previous worker is reaped.
    void record(ID3D12Device* d,ID3D12GraphicsCommandList* cmd,
                const ffxDispatchDescFrameGeneration& fg,ID3D12Resource* scene){
        if(!enabled)return;
        auto& slot=slots[fg.frameID%2];
        const auto output=slot.image->GetDesc();
        auto* real=static_cast<ID3D12Resource*>(fg.presentColor.resource);
        need(scene&&real&&real!=scene&&fg.presentColor.state==FFX_API_RESOURCE_STATE_PRESENT,"UI reference inputs");
        for(auto* r:{real,scene}){
            auto desc=r->GetDesc();
            need(desc.Width==output.Width&&desc.Height==output.Height&&desc.Format==DXGI_FORMAT_R8G8B8A8_UNORM&&
                 desc.SampleDesc.Count==1&&desc.DepthOrArraySize==1&&!(desc.Flags&D3D12_RESOURCE_FLAG_DENY_SHADER_RESOURCE),
                 "UI reference format");
        }
        auto cpu=slot.heap->GetCPUDescriptorHandleForHeapStart();
        const auto step=d->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV);
        d->CreateShaderResourceView(scene,nullptr,cpu);cpu.ptr+=step;
        d->CreateShaderResourceView(real,nullptr,cpu);cpu.ptr+=step;
        d->CreateUnorderedAccessView(slot.image.Get(),nullptr,nullptr,cpu);
        D3D12_RESOURCE_BARRIER bars[2]{};
        bars[0].Transition={real,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,D3D12_RESOURCE_STATE_PRESENT,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE};
        bars[1].Transition={slot.image.Get(),D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,D3D12_RESOURCE_STATE_UNORDERED_ACCESS};
        cmd->ResourceBarrier(2,bars);
        auto* heap=slot.heap.Get();
        cmd->SetDescriptorHeaps(1,&heap);
        cmd->SetComputeRootSignature(root.Get());
        cmd->SetComputeRootDescriptorTable(0,heap->GetGPUDescriptorHandleForHeapStart());
        cmd->SetPipelineState(pso.Get());
        cmd->Dispatch(UINT((output.Width+7)/8),(output.Height+7)/8,1);
        for(auto& b:bars)std::swap(b.Transition.StateBefore,b.Transition.StateAfter);
        cmd->ResourceBarrier(2,bars);
        if(fg.frameID<4||fg.frameID%240==0)log("UI_REFERENCE recorded=%llu",fg.frameID);
    }
};
}
