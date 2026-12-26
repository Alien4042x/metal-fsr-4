// Run once per queue type. The submitting thread must be able to enqueue the
// entire suffix, observe the prefix and only then release the queue from CPU.
#include <windows.h>
#include <d3d12.h>
#include <wrl/client.h>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>

using Microsoft::WRL::ComPtr;
using Clock = std::chrono::steady_clock;
static std::atomic<const char*> stage{"startup"};
static const char* mode;

static void need(bool ok, const char* what, HRESULT hr = E_FAIL) {
    if (ok) return;
    std::fprintf(stderr, "QUEUE_WAIT FAIL type=%s stage=%s reason=%s hr=%08lx\n",
                 mode, stage.load(), what, static_cast<unsigned long>(hr));
    // No unwinding of resources still in use by a blocked GPU queue.
    TerminateProcess(GetCurrentProcess(), 1);
}
static void check(HRESULT hr, const char* what) { need(SUCCEEDED(hr), what, hr); }

static DWORD WINAPI probe(void*) {
    stage = "device";
    ComPtr<ID3D12Device> device;
    check(D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&device)), "device");
    D3D12_COMMAND_QUEUE_DESC desc{};
    desc.Type = !std::strcmp(mode, "direct") ? D3D12_COMMAND_LIST_TYPE_DIRECT : D3D12_COMMAND_LIST_TYPE_COMPUTE;
    ComPtr<ID3D12CommandQueue> queue;
    check(device->CreateCommandQueue(&desc, IID_PPV_ARGS(&queue)), "queue");
    need(queue->GetDesc().Type == desc.Type, "wrong_queue_type");
    ComPtr<ID3D12Fence> gpu, gate;
    check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&gpu)), "gpu_fence");
    check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&gate)), "cpu_fence");
    need(gpu->GetCompletedValue() == 0 && gate->GetCompletedValue() == 0, "initial_fences");
    HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    need(event != nullptr, "event");

    stage = "buffers";
    auto buffer = [&](D3D12_HEAP_TYPE type, D3D12_RESOURCE_STATES state) {
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = type;
        D3D12_RESOURCE_DESC b{};
        b.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        b.Width = sizeof(UINT);
        b.Height = b.DepthOrArraySize = b.MipLevels = b.SampleDesc.Count = 1;
        b.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        ComPtr<ID3D12Resource> r;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &b, state, nullptr,
                                              IID_PPV_ARGS(&r)), "buffer");
        return r;
    };
    auto upload = buffer(D3D12_HEAP_TYPE_UPLOAD, D3D12_RESOURCE_STATE_GENERIC_READ);
    auto result = buffer(D3D12_HEAP_TYPE_READBACK, D3D12_RESOURCE_STATE_COPY_DEST);
    void *src = nullptr, *dst = nullptr;
    D3D12_RANGE none{};
    check(upload->Map(0, &none, &src), "map_upload");
    check(result->Map(0, nullptr, &dst), "map_readback");
    need(src && dst, "empty_mapping");
    auto input = static_cast<volatile UINT*>(src);
    auto output = static_cast<volatile const UINT*>(dst);
    constexpr UINT first = 0x13579bdf, last = 0x2468ace0;
    *input = first;
    MemoryBarrier();
    ComPtr<ID3D12CommandAllocator> allocator;
    check(device->CreateCommandAllocator(desc.Type, IID_PPV_ARGS(&allocator)), "allocator");
    ComPtr<ID3D12GraphicsCommandList> lists[2];
    for (auto& list : lists) {
        check(device->CreateCommandList(0, desc.Type, allocator.Get(), nullptr, IID_PPV_ARGS(&list)), "list");
        list->CopyBufferRegion(result.Get(), 0, upload.Get(), 0, sizeof(UINT));
        check(list->Close(), "close");
    }

    stage = "prefix";
    ID3D12CommandList* cmd = lists[0].Get();
    queue->ExecuteCommandLists(1, &cmd);
    check(queue->Signal(gpu.Get(), 1), "prefix_signal");
    stage = "queue_wait";
    const auto start = Clock::now();
    check(queue->Wait(gate.Get(), 1), "queue_wait");
    const auto returned = Clock::now();
    stage = "suffix";
    cmd = lists[1].Get();
    queue->ExecuteCommandLists(1, &cmd);
    check(queue->Signal(gpu.Get(), 2), "suffix_signal");
    const auto posted = Clock::now();
    std::printf("QUEUE_WAIT POSTED type=%s wait_ms=%.3f suffix_ms=%.3f\n", mode,
                std::chrono::duration<double, std::milli>(returned-start).count(),
                std::chrono::duration<double, std::milli>(posted-returned).count());

    stage = "prefix_completion";
    check(gpu->SetEventOnCompletion(1, event), "prefix_event");
    need(WaitForSingleObject(event, 5000) == WAIT_OBJECT_0, "prefix_wait");
    stage = "closed_gate";
    check(gpu->SetEventOnCompletion(2, event), "suffix_event");
    need(WaitForSingleObject(event, 100) == WAIT_TIMEOUT, "suffix_not_blocked_or_wait_failed");
    need(gpu->GetCompletedValue() == 1 && gate->GetCompletedValue() == 0, "closed_gate_fences");
    const UINT before = *output;
    need(before == first, "prefix_data");
    // A copy executed before the CPU signal would still have read 'first'.
    *input = last;
    MemoryBarrier();
    stage = "cpu_signal";
    check(gate->Signal(1), "cpu_signal");
    stage = "suffix_completion";
    need(WaitForSingleObject(event, 5000) == WAIT_OBJECT_0, "suffix_wait");
    check(device->GetDeviceRemovedReason(), "device_removed");
    need(gpu->GetCompletedValue() == 2 && gate->GetCompletedValue() == 1, "final_fences");
    const UINT after = *output;
    need(after == last, "suffix_data");
    std::printf("QUEUE_WAIT DATA type=%s before=%08x after=%08x gpu=1,2 gate=0,1\n", mode, before, after);
    stage = "cleanup";
    result->Unmap(0, &none);
    upload->Unmap(0, nullptr);
    CloseHandle(event);
    return 0;
}

int main(int argc, char** argv) {
    if (argc != 2 || (std::strcmp(argv[1], "direct") && std::strcmp(argv[1], "compute"))) {
        std::fprintf(stderr, "usage: test_queue_wait.exe direct|compute\n");
        return 2;
    }
    mode = argv[1];
    setbuf(stdout, nullptr);
    // This watchdog also covers a host-side stall inside a driver call.
    HANDLE worker = CreateThread(nullptr, 0, probe, nullptr, 0, nullptr);
    need(worker != nullptr, "worker");
    const auto status = WaitForSingleObject(worker, 20000);
    need(status == WAIT_OBJECT_0, status == WAIT_TIMEOUT ? "watchdog_timeout" : "watchdog_wait_failed");
    DWORD code = 1;
    need(GetExitCodeThread(worker, &code) && code == 0, "worker_exit");
    CloseHandle(worker);
    std::printf("QUEUE_WAIT PASS type=%s\n", mode);
    return 0;
}
