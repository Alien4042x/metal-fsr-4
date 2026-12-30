#pragma once
#include <cstring>
#include <cwchar>
#include <memory>
#include "extent.hpp"

namespace wfGame401 {
inline void log(const char*,...);

// One optional capture of the SDK's full presentColor (including UI), then
// the next outputs[0] and presentColor. No extra command lists or queue waits.
// Access is serialized by TailTrial::pending across recording and submission.
class Triplet {
    enum Phase { Off, Armed, FirstPending, Next, PairPending } phase=Off;
    UINT width=0,height=0;
    static constexpr const wchar_t* names[]={L"previous.raw",L"generated.raw",L"current.raw",
                                              L"clean_previous.raw",L"clean_current.raw"};
    UINT slots=3;
    wchar_t base[MAX_PATH]{};
    UINT prefix=0;
    UINT64 nextPoll=0,previous=0,slotBytes=0;
    UINT rowBytes=0,transfer=0;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT layout{};
    Microsoft::WRL::ComPtr<ID3D12Resource> buffer;

    const wchar_t* path(const wchar_t* name) {
        std::wcscpy(base+prefix,name);
        return base;
    }
    void fail(const char* reason) {
        phase=Off;
        buffer.Reset();
        log("TRIPLET status=failed reason=%s",reason);
    }
    bool triggered() {
        const auto now=GetTickCount64();
        if(now<nextPoll)return false;
        nextPoll=now+32;
        auto attr=GetFileAttributesW(path(L"capture.trigger"));
        if(attr==INVALID_FILE_ATTRIBUTES) {
            if(GetLastError()!=ERROR_FILE_NOT_FOUND)fail("trigger_read");
            return false;
        }
        if(attr&(FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT)) {
            fail("trigger_type");return false;
        }
        return true;
    }
    static UINT pixelBytes(DXGI_FORMAT format) {
        switch(format) {
            case DXGI_FORMAT_R8G8B8A8_UNORM: case DXGI_FORMAT_R8G8B8A8_UNORM_SRGB:
            case DXGI_FORMAT_B8G8R8A8_UNORM: case DXGI_FORMAT_B8G8R8A8_UNORM_SRGB:
            case DXGI_FORMAT_R10G10B10A2_UNORM:return 4;
            case DXGI_FORMAT_R16G16B16A16_FLOAT:return 8;
            default:return 0;
        }
    }
    bool valid(const D3D12_RESOURCE_DESC& d) const {
        return d.Dimension==D3D12_RESOURCE_DIMENSION_TEXTURE2D && d.Width==width && d.Height==height &&
               d.DepthOrArraySize==1 && d.MipLevels==1 && d.SampleDesc.Count==1 && pixelBytes(d.Format);
    }
    bool allocate(ID3D12Device* device,const D3D12_RESOURCE_DESC& d) {
        UINT rows=0;
        UINT64 bytes=0,total=0;
        device->GetCopyableFootprints(&d,0,1,0,&layout,&rows,&bytes,&total);
        const auto& f=layout.Footprint;
        rowBytes=width*pixelBytes(d.Format);
        slotBytes=UINT64(f.RowPitch)*height;
        if(layout.Offset || f.Format!=d.Format || f.Width!=width || f.Height!=height || f.Depth!=1 ||
           rows!=height || bytes!=rowBytes || f.RowPitch<bytes || f.RowPitch>65536 ||
           f.RowPitch%D3D12_TEXTURE_DATA_PITCH_ALIGNMENT || slotBytes%D3D12_TEXTURE_DATA_PLACEMENT_ALIGNMENT ||
           total<slotBytes-f.RowPitch+bytes || total>slotBytes)return false;
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type=D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC desc{};
        desc.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
        desc.Width=slots*slotBytes;
        desc.Height=desc.DepthOrArraySize=desc.MipLevels=desc.SampleDesc.Count=1;
        desc.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        return SUCCEEDED(device->CreateCommittedResource(&heap,D3D12_HEAP_FLAG_NONE,&desc,
                         D3D12_RESOURCE_STATE_COPY_DEST,nullptr,IID_PPV_ARGS(buffer.GetAddressOf()))) && buffer;
    }
    void copy(ID3D12GraphicsCommandList* tail,ID3D12Resource* src,D3D12_RESOURCE_STATES state,UINT slot) {
        D3D12_RESOURCE_BARRIER b{};
        b.Type=D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        b.Transition={src,D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,state,D3D12_RESOURCE_STATE_COPY_SOURCE};
        D3D12_TEXTURE_COPY_LOCATION from{},to{};
        from.pResource=src;
        from.Type=D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        to.pResource=buffer.Get();
        to.Type=D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        to.PlacedFootprint=layout;
        to.PlacedFootprint.Offset=slotBytes*slot;
        tail->ResourceBarrier(1,&b);
        tail->CopyTextureRegion(&to,0,0,0,&from,nullptr);
        std::swap(b.Transition.StateBefore,b.Transition.StateAfter);
        tail->ResourceBarrier(1,&b);
    }
    static bool writeNew(const wchar_t* file,const void* bytes,DWORD count) {
        auto h=CreateFileW(file,GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
        if(h==INVALID_HANDLE_VALUE)return false;
        DWORD written=0;
        bool ok=WriteFile(h,bytes,count,&written,nullptr) && written==count;
        ok=CloseHandle(h) && ok;
        if(!ok)DeleteFileW(file);
        return ok;
    }
    bool save() {
        const auto size=rowBytes*height;
        std::unique_ptr<unsigned char[]> packed(new(std::nothrow) unsigned char[size]);
        D3D12_RANGE read{0,SIZE_T(slots*slotBytes)},none{};
        void* mapped=nullptr;
        if(!packed || FAILED(buffer->Map(0,&read,&mapped)))return false;
        char hashes[5][65]{};
        UINT saved=0;
        for(;mapped && saved<slots;++saved) {
            const auto* src=static_cast<const unsigned char*>(mapped)+saved*slotBytes;
            for(UINT y=0;y<height;++y)
                std::memcpy(packed.get()+y*rowBytes,src+y*layout.Footprint.RowPitch,rowBytes);
            if(!metalFgShaderCache::sha256(packed.get(),size,hashes[saved]) ||
               !writeNew(path(names[saved]),packed.get(),size))break;
        }
        buffer->Unmap(0,&none);
        // Publish the manifest last. Never replace a previous run's files.
        if(saved==slots) {
            char json[768]{};
            int n=std::snprintf(json,sizeof(json),
                "{\"version\":1,\"previous_id\":%llu,\"generated_id\":%llu,\"current_id\":%llu,"
                "\"width\":%u,\"height\":%u,\"format\":%u,\"row_bytes\":%u,\"transfer\":%u,"
                "\"previous_sha256\":\"%s\",\"generated_sha256\":\"%s\",\"current_sha256\":\"%s\","
                "\"clean_previous_sha256\":\"%s\",\"clean_current_sha256\":\"%s\"}\n",
                previous,previous+1,previous+1,width,height,unsigned(layout.Footprint.Format),
                rowBytes,transfer,hashes[0],hashes[1],hashes[2],hashes[3],hashes[4]);
            wchar_t temporary[MAX_PATH]{};
            std::wcscpy(temporary,path(L"triplet.json.part"));
            if(n>0 && size_t(n)<sizeof(json) && writeNew(temporary,json,DWORD(n))) {
                if(MoveFileW(temporary,path(L"triplet.json")))return true;
                DeleteFileW(temporary);
            }
        }
        while(saved)DeleteFileW(path(names[--saved]));
        return false;
    }
public:
    void close(){phase=Off;buffer.Reset();}
    Triplet() {
        auto n=GetEnvironmentVariableW(L"METAL_FG401_TRIPLET_DIR",base,MAX_PATH);
        if(!n)return;
        if(n<4 || n>MAX_PATH-24 || base[1]!=L':' || base[2]!=L'\\') {
            fail("directory");return;
        }
        if(base[n-1]!=L'\\')base[n++]=L'\\';
        prefix=n;
        phase=Armed;
        log("TRIPLET status=armed trigger=capture.trigger");
    }
    // Called after the complete SDK recording. The DX12 SDK restores external
    // resources to their incoming states. Accept only the swapchain contract
    // (PRESENT and UAV). Append to the physical continuation before its Close.
    void record(ID3D12Device* device,ID3D12GraphicsCommandList* tail,
                const ffxDispatchDescFrameGeneration& fg,bool prepareReset,ID3D12Resource* clean) {
        if(phase!=Armed && phase!=Next)return;
        const bool first=phase==Armed;
        if(first && (fg.reset || prepareReset || !triggered()))return;
        if(fg.reset || prepareReset || fg.frameID==UINT64_MAX || (!first && fg.frameID!=previous+1))
            return fail("history");
        auto* real=static_cast<ID3D12Resource*>(fg.presentColor.resource);
        auto* generated=static_cast<ID3D12Resource*>(fg.outputs[0].resource);
        auto rect=fg.generationRect;
        if(first) {
            if(!extent::display(rect.width,rect.height))return fail("display_size");
            width=rect.width;
            height=rect.height;
        }
        if(!device || !tail || fg.numGeneratedFrames!=1 || !real || !generated || real==generated ||
           rect.left || rect.top || rect.width!=int(width) || rect.height!=int(height) ||
           fg.presentColor.state!=FFX_API_RESOURCE_STATE_PRESENT ||
           fg.outputs[0].state!=FFX_API_RESOURCE_STATE_UNORDERED_ACCESS)
            return fail("sdk_contract");
        const auto d=real->GetDesc(),out=generated->GetDesc();
        if(!valid(d) || !valid(out) || d.Format!=out.Format ||
           !(out.Flags&D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS) ||
           fg.backbufferTransferFunction>FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SCRGB)
            return fail("surface");
        if(first && clean)slots=5;
        if(slots==5 && (!clean || clean==real || clean==generated || !valid(clean->GetDesc()) ||
                        clean->GetDesc().Format!=d.Format))return fail("clean_surface");
        if(first) {
            if(!allocate(device,d))return fail("readback_layout_or_allocation");
            previous=fg.frameID;
            transfer=fg.backbufferTransferFunction;
            copy(tail,real,D3D12_RESOURCE_STATE_PRESENT,0);
            if(slots==5)copy(tail,clean,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,3);
            phase=FirstPending;
        } else {
            if(d.Format!=layout.Footprint.Format || fg.backbufferTransferFunction!=transfer)
                return fail("format_changed");
            copy(tail,generated,D3D12_RESOURCE_STATE_UNORDERED_ACCESS,1);
            copy(tail,real,D3D12_RESOURCE_STATE_PRESENT,2);
            if(slots==5)copy(tail,clean,D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,4);
            phase=PairPending;
        }
    }
    // Only after the queue wait AND successful split completion. On a failed
    // submission the session retains its buffer and publishes nothing.
    void complete(UINT64 id) {
        if(phase!=FirstPending && phase!=PairPending)return;
        if(id!=previous+unsigned(phase==PairPending))return fail("submission_id");
        if(phase==FirstPending){phase=Next;return;}
        if(!save())return fail("map_hash_or_write");
        phase=Off;
        buffer.Reset();
        log("TRIPLET status=saved previous=%llu generated=%llu current=%llu format=%u",
            previous,id,id,unsigned(layout.Footprint.Format));
    }
};
}
