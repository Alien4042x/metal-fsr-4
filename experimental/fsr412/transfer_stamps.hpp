#pragma once
#include <wrl/client.h>

// Instrumented Cube build only. Resolve after the ordered head and tail on
// the same direct queue. Read only once that split's completion fence passed.
struct TransferStamps {
    Microsoft::WRL::ComPtr<ID3D12QueryHeap> heap;
    Microsoft::WRL::ComPtr<ID3D12Resource> data;
    long long entered=0, mapped=0, returned=0, unmapped=0;
    void init(ID3D12Device* device,ID3D12Resource* storage) {
        data.Attach(storage);
        D3D12_QUERY_HEAP_DESC desc{D3D12_QUERY_HEAP_TYPE_TIMESTAMP,3,0};
        check(device->CreateQueryHeap(&desc,IID_PPV_ARGS(&heap)),"transfer heap");
    }
    void mark(ID3D12GraphicsCommandList* cmd,unsigned index) {
        cmd->EndQuery(heap.Get(),D3D12_QUERY_TYPE_TIMESTAMP,index);
        if(index==2)cmd->ResolveQueryData(heap.Get(),D3D12_QUERY_TYPE_TIMESTAMP,0,3,data.Get(),0);
    }
    void report(unsigned sequence) {
        UINT64 ticks[3]{};
        void* p=nullptr;
        D3D12_RANGE read{0,sizeof(ticks)},none{};
        check(data->Map(0,&read,&p),"transfer ticks");
        memcpy(ticks,p,sizeof(ticks));
        data->Unmap(0,&none);
        printf("TRANSFER_STAMP seq=%u begin=%llu read=%llu upload=%llu enter=%lld mapped=%lld returned=%lld unmapped=%lld\n",
               sequence,ticks[0],ticks[1],ticks[2],entered,mapped,returned,unmapped);
    }
};
