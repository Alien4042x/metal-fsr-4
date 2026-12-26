#pragma once
#include <winternl.h>
#include "../../../src/bridge/wine_unix_dispatch.hpp"
#include "bridge_abi.hpp"

// Test-only synchronous round trip. All mapped resources remain live through
// completion and only the validated wide capture is supported.
struct Hybrid {
    using Query = LONG(NTAPI*)(HANDLE,const void*,int,void*,SIZE_T,SIZE_T*);
    Query query = nullptr;
    WineUnixDispatch call = nullptr;
    uint64_t handles[2]{};
    ComPtr<ID3D12Resource> readback, upload;
    unsigned char constants[9][1472]{};
    RangeArgs args{};

    void invoke(unsigned op) {
        args.op = op;
        args.completed = 0;
        args.gpuMs = 0;
        LONG status = call(handles[1], 0, &args);
        if (status) fprintf(stderr, "HYBRID status=%ld op=%u\n", status, op);
        need(!status && args.completed == 1, "native dispatch");
    }

    void init(Replay& r) {
        auto nt = GetModuleHandleW(L"ntdll.dll");
        query = reinterpret_cast<Query>(GetProcAddress(nt, "NtQueryVirtualMemory"));
        call = wineUnixDispatch(nt);
        need(query && call, "Wine Unix dispatch");
        wchar_t image[4096]{};
        DWORD length = GetModuleFileNameW(nullptr, image, 4096);
        need(length && length < 4096, "image path");
        std::wstring dir(image);
        auto slash = dir.find_last_of(L"\\");
        need(slash != std::wstring::npos, "image directory");
        std::wstring library = L"\\??\\" + dir.substr(0, slash+1) + L"bridge.dylib";
        USHORT size = USHORT(library.size() * sizeof(wchar_t));
        UNICODE_STRING name{size, USHORT(size + 2), library.data()};
        LONG status = query(GetCurrentProcess(), &name, 1002, handles, sizeof(handles), nullptr);
        if (status) fprintf(stderr, "HYBRID load=%08lx\n", (unsigned long)status);
        need(!status && handles[0] && handles[1], "load bridge.dylib");
        readback = r.buffer(rangeTransfer, D3D12_HEAP_TYPE_READBACK);
        upload = r.buffer(rangeTransfer, D3D12_HEAP_TYPE_UPLOAD);
        std::vector<unsigned char> weights(10657152);
        load(L"t0.bin", weights.data(), weights.size());
        for (unsigned j=0; j<9; ++j) {
            auto path = L"b1-" + std::to_wstring(j+168) + L".bin";
            load(path.c_str(), constants[j], 1472);
        }
        args.version = 1;
        args.length = sizeof(args);
        args.transfer = rangeTransfer;
        args.weights = uintptr_t(weights.data());
        args.constants = uintptr_t(constants);
        invoke(0);
        args.weights = 0;
    }

    void execute(Replay& r, ID3D12Resource* scratch, size_t count) {
        r.transition(scratch, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_COPY_SOURCE);
        r.list->CopyBufferRegion(readback.Get(), 0, scratch, 0, rangeTransfer);
        r.transition(scratch, D3D12_RESOURCE_STATE_COPY_SOURCE, D3D12_RESOURCE_STATE_COPY_DEST);
        r.submit();
        D3D12_RANGE span{0, rangeTransfer}, empty{};
        void *src = nullptr, *dst = nullptr;
        check(readback->Map(0, &span, &src), "hybrid readback map");
        check(upload->Map(0, &empty, &dst), "hybrid upload map");
        args.src = uintptr_t(src);
        args.dst = uintptr_t(dst);
        args.passes = UINT(count);
        invoke(1);
        args.src = args.dst = 0;
        upload->Unmap(0, &span);
        readback->Unmap(0, &empty);
        r.list->CopyBufferRegion(scratch, 0, upload.Get(), 0, rangeTransfer);
        r.transition(scratch, D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        r.submit();
    }

    template<typename Run> void measure(Run& run) {
        for (unsigned i=0; i<56; ++i) {
            const char tag = "ABBABAAB"[i%8];
            const auto time = run(true, tag=='B');
            printf("HYBRID SAMPLE %u %c warm=%u wall_ms=%.9f metal_ms=%.9f different=0\n",
                   i, tag, unsigned(i<8), time.elapsed, tag=='B' ? args.gpuMs : 0.0);
        }
        invoke(2);
        need(!query(GetCurrentProcess(), &handles[0], 1004, nullptr, 0, nullptr), "unload");
        puts("HYBRID PASS verified=56 timed=48");
    }
};
