#pragma once
// Replay the current translated DXIL on the captured scratch allocation.
// Keep reset and readback on separate, completed lists outside the GPU interval.
#include <windows.h>
#include <dxgi1_4.h>
#include <d3d12.h>
#include <wrl/client.h>
#include <chrono>
#include <type_traits>
#include <string>
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cstring>

using Microsoft::WRL::ComPtr;
using Clock = std::chrono::steady_clock;

extern const char replayName[];

static void need(bool ok, const char* message) {
    if (!ok) {
        fprintf(stderr, "%s FAIL %s\n", replayName, message);
        exit(1);
    }
}
static void check(HRESULT hr, const char* message) {
    if (FAILED(hr)) fprintf(stderr, "%s HRESULT %08lx\n", replayName, (unsigned long)hr);
    need(SUCCEEDED(hr), message);
}
static void load(const wchar_t* name, void* dst, size_t size) {
    FILE* file = _wfopen(name, L"rb");
    need(file && fread(dst, 1, size, file) == size && fgetc(file) == EOF &&
         !ferror(file) && !fclose(file), "invalid file");
}

struct Replay {
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12CommandQueue> queue;
    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> list;
    ComPtr<ID3D12Fence> fence;
    UINT64 serial = 0;
    HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);

    Replay() {
        need(event != nullptr, "event");
        ComPtr<IDXGIFactory4> factory;
        ComPtr<IDXGIAdapter1> adapter;
        check(CreateDXGIFactory2(0, IID_PPV_ARGS(&factory)), "factory");
        check(factory->EnumAdapters1(0, &adapter), "adapter");
        DXGI_ADAPTER_DESC1 desc{};
        check(adapter->GetDesc1(&desc), "adapter description");
        printf("%s DEVICE %ls\n", replayName, desc.Description);
        check(D3D12CreateDevice(adapter.Get(), D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&device)), "device");
        D3D12_COMMAND_QUEUE_DESC q{};
        check(device->CreateCommandQueue(&q, IID_PPV_ARGS(&queue)), "queue");
        check(device->CreateCommandAllocator(q.Type, IID_PPV_ARGS(&allocator)), "allocator");
        check(device->CreateCommandList(0, q.Type, allocator.Get(), nullptr, IID_PPV_ARGS(&list)), "list");
        check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)), "fence");
    }
    ~Replay() { CloseHandle(event); }

    double submit() {
        check(list->Close(), "close");
        ID3D12CommandList* commands[] = {list.Get()};
        const auto start = Clock::now();
        queue->ExecuteCommandLists(1, commands);
        check(queue->Signal(fence.Get(), ++serial), "signal");
        check(fence->SetEventOnCompletion(serial, event), "completion event");
        need(WaitForSingleObject(event, 10000) == WAIT_OBJECT_0 && fence->GetCompletedValue() == serial,
             "completion");
        const auto end = Clock::now();
        check(device->GetDeviceRemovedReason(), "device removed");
        check(allocator->Reset(), "allocator reset");
        check(list->Reset(allocator.Get(), nullptr), "reset");
        return std::chrono::duration<double, std::milli>(end - start).count();
    }

    ComPtr<ID3D12Resource> buffer(UINT64 size, D3D12_HEAP_TYPE type, const wchar_t* path = nullptr,
                                 bool writable = false) {
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = type;
        D3D12_RESOURCE_DESC b{};
        b.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        b.Width = size;
        b.Height = b.DepthOrArraySize = b.MipLevels = b.SampleDesc.Count = 1;
        b.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        if (writable) b.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        auto initial = type == D3D12_HEAP_TYPE_UPLOAD ? D3D12_RESOURCE_STATE_GENERIC_READ :
                                                       D3D12_RESOURCE_STATE_COPY_DEST;
        ComPtr<ID3D12Resource> result;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &b, initial, nullptr,
                                              IID_PPV_ARGS(&result)), "buffer");
        if (path) {
            void* ptr = nullptr;
            D3D12_RANGE empty{};
            check(result->Map(0, &empty, &ptr), "map input");
            load(path, ptr, size);
            result->Unmap(0, nullptr);
        }
        return result;
    }

    void transition(ID3D12Resource* buffer, D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after) {
        D3D12_RESOURCE_BARRIER b{};
        b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        b.Transition = {buffer, 0, before, after};
        list->ResourceBarrier(1, &b);
    }
};

struct Pass {
    std::wstring shader, constants;
    size_t bytes;
    UINT x, y;
    bool hasWeights;
};

static ComPtr<ID3D12RootSignature> makeRoot(ID3D12Device* d, bool hasWeights) {
    D3D12_DESCRIPTOR_RANGE ranges[] = {{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 0, 0, 0},
                                        {D3D12_DESCRIPTOR_RANGE_TYPE_UAV, 1, 0, 0, 0}};
    D3D12_ROOT_PARAMETER params[3]{};
    for (unsigned i = 0; i < 2; ++i) {
        params[i].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[i].DescriptorTable = {1, &ranges[i]};
    }
    params[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
    params[2].Descriptor = {1, 0};
    const UINT skip = hasWeights ? 0 : 1;
    D3D12_ROOT_SIGNATURE_DESC rd{3 - skip, params + skip, 0, nullptr, D3D12_ROOT_SIGNATURE_FLAG_NONE};
    ComPtr<ID3DBlob> blob;
    check(D3D12SerializeRootSignature(&rd, D3D_ROOT_SIGNATURE_VERSION_1, &blob, nullptr), "serialize");
    ComPtr<ID3D12RootSignature> root;
    check(d->CreateRootSignature(0, blob->GetBufferPointer(), blob->GetBufferSize(), IID_PPV_ARGS(&root)), "root");
    return root;
}

// The optional prefix check stops immediately before the final dispatch.
template<size_t N, typename Bridge = std::nullptr_t>
static int replay(const Pass (&passes)[N], const char* marker, const char* description,
                  bool checkPre176 = false, Bridge* bridge = nullptr) {
    constexpr UINT size = 232915648, weights = 10657152, rounds = 32;
    std::vector<unsigned char> expected(size);
    load(checkPre176 ? L"u0-pre176.bin" : L"u0-after.bin", expected.data(), size);
    Replay r;
    auto d = r.device.Get();
    auto cmd = r.list.Get();
    auto before = r.buffer(size, D3D12_HEAP_TYPE_UPLOAD, L"u0-before.bin");
    auto scratch = r.buffer(size, D3D12_HEAP_TYPE_DEFAULT, nullptr, true);
    auto output = r.buffer(size, D3D12_HEAP_TYPE_READBACK);
    auto upload = r.buffer(weights, D3D12_HEAP_TYPE_UPLOAD, L"t0.bin");
    auto initializer = r.buffer(weights, D3D12_HEAP_TYPE_DEFAULT);
    cmd->SetMarker(0, marker, UINT(strlen(marker) + 1));
    cmd->CopyBufferRegion(initializer.Get(), 0, upload.Get(), 0, weights);
    r.transition(initializer.Get(), D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    r.submit();

    D3D12_DESCRIPTOR_HEAP_DESC hd{D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 2,
                                  D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE, 0};
    ComPtr<ID3D12DescriptorHeap> heap;
    check(d->CreateDescriptorHeap(&hd, IID_PPV_ARGS(&heap)), "heap");
    auto handle = heap->GetCPUDescriptorHandleForHeapStart();
    const UINT stride = d->GetDescriptorHandleIncrementSize(hd.Type);
    D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
    srv.Format = DXGI_FORMAT_R32_TYPELESS;
    srv.ViewDimension = D3D12_SRV_DIMENSION_BUFFER;
    srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    srv.Buffer.NumElements = weights / 4;
    srv.Buffer.Flags = D3D12_BUFFER_SRV_FLAG_RAW;
    d->CreateShaderResourceView(initializer.Get(), &srv, handle);
    handle.ptr += stride;
    D3D12_UNORDERED_ACCESS_VIEW_DESC uav{};
    uav.Format = DXGI_FORMAT_R32_TYPELESS;
    uav.ViewDimension = D3D12_UAV_DIMENSION_BUFFER;
    uav.Buffer.NumElements = size / 4;
    uav.Buffer.Flags = D3D12_BUFFER_UAV_FLAG_RAW;
    d->CreateUnorderedAccessView(scratch.Get(), nullptr, &uav, handle);

    ComPtr<ID3D12RootSignature> roots[2];
    ComPtr<ID3D12PipelineState> pso[N];
    ComPtr<ID3D12Resource> cb[N];
    for (size_t j = 0; j < N; ++j) {
        const auto& pass = passes[j];
        auto& root = roots[pass.hasWeights];
        if (!root) root = makeRoot(d, pass.hasWeights);
        cb[j] = r.buffer(1472, D3D12_HEAP_TYPE_UPLOAD, pass.constants.c_str());
        std::vector<unsigned char> code(pass.bytes);
        load(pass.shader.c_str(), code.data(), code.size());
        D3D12_COMPUTE_PIPELINE_STATE_DESC pd{};
        pd.pRootSignature = root.Get();
        pd.CS = {code.data(), code.size()};
        check(d->CreateComputePipelineState(&pd, IID_PPV_ARGS(&pso[j])), "compute PSO");
    }
    UINT64 hz = 0;
    check(r.queue->GetTimestampFrequency(&hz), "frequency");
    need(hz > 0, "timestamp frequency");
    D3D12_QUERY_HEAP_DESC qd{D3D12_QUERY_HEAP_TYPE_TIMESTAMP, 2, 0};
    ComPtr<ID3D12QueryHeap> stamps;
    check(d->CreateQueryHeap(&qd, IID_PPV_ARGS(&stamps)), "timestamps");
    auto ticks = r.buffer(16, D3D12_HEAP_TYPE_READBACK);
    printf("%s READY hz=%llu %s bytes=%u\n", replayName, hz, description, size);
    struct Timings { double upload, compute, readback, elapsed; };
    auto run = [&](bool timed, bool viaMetal = false) {
        r.list->CopyBufferRegion(scratch.Get(), 0, before.Get(), 0, size);
        r.transition(scratch.Get(), D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        const double uploadMs = r.submit();

        const size_t count = timed ? N : N - 1;
        const bool timestamps = timed && !bridge;
        double wall = 0;
        // The hybrid comparison measures from the same UAV state through
        // encoding, both queue waits and return to that same UAV state.
        const auto start = Clock::now();
        if (viaMetal) {
            if constexpr (!std::is_same_v<Bridge, std::nullptr_t>)
                bridge->execute(r, scratch.Get(), count);
            else need(false, "no Metal bridge");
        } else {
            ID3D12DescriptorHeap* heaps[] = {heap.Get()};
            cmd->SetDescriptorHeaps(1, heaps);
            for (size_t j = 0; j < count; ++j) {
                if (j) {
                    D3D12_RESOURCE_BARRIER b{};
                    b.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
                    b.UAV.pResource = scratch.Get();
                    cmd->ResourceBarrier(1, &b);
                }
                const auto& pass = passes[j];
                cmd->SetPipelineState(pso[j].Get());
                cmd->SetComputeRootSignature(roots[pass.hasWeights].Get());
                auto table = heap->GetGPUDescriptorHandleForHeapStart();
                UINT slot = 0;
                if (pass.hasWeights) cmd->SetComputeRootDescriptorTable(slot++, table);
                table.ptr += stride;
                cmd->SetComputeRootDescriptorTable(slot++, table);
                cmd->SetComputeRootConstantBufferView(slot, cb[j]->GetGPUVirtualAddress());
                if (timestamps && j == 0) cmd->EndQuery(stamps.Get(), D3D12_QUERY_TYPE_TIMESTAMP, 0);
                cmd->Dispatch(pass.x, pass.y, 1);
            }
            if (timestamps) {
                cmd->EndQuery(stamps.Get(), D3D12_QUERY_TYPE_TIMESTAMP, 1);
                cmd->ResolveQueryData(stamps.Get(), D3D12_QUERY_TYPE_TIMESTAMP, 0, 2, ticks.Get(), 0);
            }
            wall = r.submit();

        }
        const double elapsed = std::chrono::duration<double, std::milli>(Clock::now()-start).count();

        r.transition(scratch.Get(), D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_COPY_SOURCE);
        cmd->CopyBufferRegion(output.Get(), 0, scratch.Get(), 0, size);
        r.transition(scratch.Get(), D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_COPY_DEST);
        const double readbackMs = r.submit();
        void* ptr = nullptr;
        D3D12_RANGE none{};
        check(output->Map(0, nullptr, &ptr), "map output");
        need(memcmp(expected.data(), ptr, size) == 0, timed ? "output mismatch" : "pre176 mismatch");
        output->Unmap(0, &none);
        return Timings{uploadMs, wall, readbackMs, elapsed};
    };

    if constexpr (!std::is_same_v<Bridge, std::nullptr_t>) {
        static_assert(N == 9);
        need(bridge && checkPre176, "hybrid prefix");
        bridge->init(r);
        run(false);
        run(false, true);
        printf("%s CHECK dx12_pre176=0 metal_pre176=0\n", replayName);
        load(L"u0-after.bin", expected.data(), size);
        bridge->measure(run);
        return 0;
    }
    if (checkPre176) {
        need(N > 1, "empty prefix");
        run(false);
        printf("%s CHECK pre176=0\n", replayName);
        load(L"u0-after.bin", expected.data(), size);
    }
    for (UINT i = 0; i < rounds; ++i) {
        const auto ms = run(true);
        void* ptr = nullptr;
        D3D12_RANGE none{};
        check(ticks->Map(0, nullptr, &ptr), "map timestamps");
        UINT64 t[2];
        memcpy(t, ptr, sizeof(t));
        ticks->Unmap(0, &none);
        if constexpr (N > 1) {
            printf("%s SAMPLE i=%u start=%llu end=%llu wall_ms=%.9f different=0 upload_ms=%.9f readback_ms=%.9f\n",
                   replayName, i, t[0], t[1], ms.compute, ms.upload, ms.readback);
        } else {
            printf("%s SAMPLE i=%u start=%llu end=%llu wall_ms=%.9f different=0\n",
                   replayName, i, t[0], t[1], ms.compute);
        }
    }
    printf("%s PASS verified=32 timed=24\n", replayName);
    return 0;
}
