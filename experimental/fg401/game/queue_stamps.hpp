#pragma once
#if defined(WF_FG401_CUBE_TIMING) || defined(WF_FG401_ASYNC)
#include <cstring>

namespace wfGame401::bench {
// One outstanding Cube split. Separate submissions bracket the physical lists,
// so the intervals include queue scheduling and marker submission overhead.
class QueueStamps {
    static constexpr unsigned count=6;
    template<class T> using Ptr=Microsoft::WRL::ComPtr<T>;
    Ptr<ID3D12CommandQueue> queue;
    Ptr<ID3D12QueryHeap> heap;
    Ptr<ID3D12Resource> ticks;
    Ptr<ID3D12CommandAllocator> allocator;
    Ptr<ID3D12GraphicsCommandList> markers[count];
    UINT64 frequency=0,previousEnd=0;
    unsigned next=0;
    bool ready=false;

    bool unavailable(const char* stage,HRESULT hr){
        log("STAMP_UNAVAILABLE stage=%s hr=%08lx",stage,static_cast<unsigned long>(hr));
        return false;
    }
public:
    bool init(ID3D12Device* device,ID3D12CommandQueue* q){
        if(next||!device||!q)return false;
        if(queue.Get()==q)return ready;
        // The SDK can replace its queue between test blocks. Only switch
        // resources after report() has retired every previous submission.
        *this=QueueStamps{};
        queue=q;
        const auto type=q->GetDesc().Type;
        if(type!=D3D12_COMMAND_LIST_TYPE_DIRECT&&type!=D3D12_COMMAND_LIST_TYPE_COMPUTE)
            return unavailable("queue_type",E_INVALIDARG);
        auto hr=q->GetTimestampFrequency(&frequency);
        if(FAILED(hr)||!frequency)return unavailable("frequency",hr);
#ifdef WF_FG401_ASYNC
        // A separate graphics queue brackets the following scene. The
        // analyzer must verify the time bases before intersecting intervals.
        UINT64 gpu=0,cpu=0;
        auto rc=q->GetClockCalibration(&gpu,&cpu);
        log("COMPUTE_CLOCK hr=%08lx gpu=%llu cpu=%llu",static_cast<unsigned long>(rc),gpu,cpu);
#endif
        D3D12_QUERY_HEAP_DESC queries{D3D12_QUERY_HEAP_TYPE_TIMESTAMP,count,0};
        hr=device->CreateQueryHeap(&queries,IID_PPV_ARGS(heap.GetAddressOf()));
        if(FAILED(hr)||!heap)return unavailable("query_heap",hr);
        D3D12_HEAP_PROPERTIES props{};
        props.Type=D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC buffer{};
        buffer.Dimension=D3D12_RESOURCE_DIMENSION_BUFFER;
        buffer.Width=count*sizeof(UINT64);
        buffer.Height=buffer.DepthOrArraySize=buffer.MipLevels=buffer.SampleDesc.Count=1;
        buffer.Layout=D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        hr=device->CreateCommittedResource(&props,D3D12_HEAP_FLAG_NONE,&buffer,D3D12_RESOURCE_STATE_COPY_DEST,
                                          nullptr,IID_PPV_ARGS(ticks.GetAddressOf()));
        if(FAILED(hr)||!ticks)return unavailable("readback",hr);
        hr=device->CreateCommandAllocator(type,IID_PPV_ARGS(allocator.GetAddressOf()));
        if(FAILED(hr)||!allocator)return unavailable("allocator",hr);
        // Record once, one open list per allocator. No reset or re-recording.
        for(unsigned i=0;i<count;++i){
            auto& cmd=markers[i];
            hr=device->CreateCommandList(0,type,allocator.Get(),nullptr,IID_PPV_ARGS(cmd.GetAddressOf()));
            if(FAILED(hr)||!cmd)return unavailable("list",hr);
            cmd->EndQuery(heap.Get(),D3D12_QUERY_TYPE_TIMESTAMP,i);
            if(i==count-1)
                cmd->ResolveQueryData(heap.Get(),D3D12_QUERY_TYPE_TIMESTAMP,0,count,ticks.Get(),0);
            hr=cmd->Close();
            if(FAILED(hr))return unavailable("close",hr);
        }
        ready=true;
        return true;
    }
    template<class Execute>
    void mark(ID3D12CommandQueue* q,Execute execute,unsigned i){
        if(!ready)return;
        // Never resolve a heap with unissued queries or replay a live list.
        if(q!=queue.Get()||i!=next||i>=count){
            log("STAMP_INVALID reason=order expected=%u actual=%u",next,i);
            ready=false;
            return;
        }
        ID3D12CommandList* list=markers[i].Get();
        execute(q,1,&list);
        ++next;
    }
    // Called only after the worker verified the tail fence reached exactly 2.
    void report(unsigned sequence){
        if(!ready)return;
        const auto issued=next;
        next=0;
        if(issued!=count){
            log("STAMP_INVALID seq=%u reason=incomplete issued=%u",sequence,issued);
            return;
        }
        UINT64 t[count]{};
        D3D12_RANGE range{0,sizeof(t)},none{};
        void* addr=nullptr;
        const auto hr=ticks->Map(0,&range,&addr);
        if(FAILED(hr)||!addr){
            if(SUCCEEDED(hr))ticks->Unmap(0,&none);
            log("STAMP_INVALID seq=%u reason=map hr=%08lx",sequence,static_cast<unsigned long>(hr));
            return;
        }
        std::memcpy(t,addr,sizeof(t));
        ticks->Unmap(0,&none);
        // Retain zero-duration individual intervals on coarse clocks. A
        // constant trace, a stale resolve or a backwards clock is unusable.
        bool valid=t[0]>=previousEnd&&t[count-1]>t[0];
        for(unsigned i=1;i<count;++i)valid=valid&&t[i]>=t[i-1];
        if(!valid){
            log("STAMP_INVALID seq=%u reason=ticks prev=%llu t0=%llu t1=%llu t2=%llu t3=%llu t4=%llu t5=%llu",
                sequence,previousEnd,t[0],t[1],t[2],t[3],t[4],t[5]);
            return;
        }
        previousEnd=t[count-1];
        auto ms=[&](unsigned i){return (t[i+1]-t[i])*1000./frequency;};
        log("STAMP seq=%u freq=%llu t0=%llu t1=%llu t2=%llu t3=%llu t4=%llu t5=%llu "
            "head_ms=%.6f mid_ms=%.6f tail_ms=%.6f",
            sequence,frequency,t[0],t[1],t[2],t[3],t[4],t[5],ms(0),ms(2),ms(4));
    }
};
}
#endif
