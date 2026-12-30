// Headless DX12 client. Reuse one FFX context across all viewports. Only
// the queue failure cases create a second context on the same device.
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>
#include <cstdio>
#include <cstdlib>
#include <initializer_list>
#include <cstring>
#include <stdexcept>
#include <vector>
#include "fsr_upscale_api.hpp"
#include "fsr4_ffx_status.hpp"

using Microsoft::WRL::ComPtr;
using Resource = ComPtr<ID3D12Resource>;

static void need(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

static void check(HRESULT hr, const char* message) {
    if (FAILED(hr)) {
        std::fprintf(stderr, "HRESULT %08lx\n", static_cast<unsigned long>(hr));
        throw std::runtime_error(message);
    }
}

// ARM64EC can rewrite the machine field. Compare stable image metadata only.
static void image(HMODULE module, const char* name) {
    need(module != nullptr, name);
    auto base = reinterpret_cast<const BYTE*>(module);
    auto nt = reinterpret_cast<const IMAGE_NT_HEADERS64*>(base +
        reinterpret_cast<const IMAGE_DOS_HEADER*>(base)->e_lfanew);
    need(nt->Signature == IMAGE_NT_SIGNATURE, "PE signature");
    std::printf("IMAGE %s %lu %lu\n", name, nt->FileHeader.TimeDateStamp, nt->OptionalHeader.SizeOfImage);
}

struct Test {
    bool recovery = false, inverted = true, nativeAA = false, automatic = false;
    bool exposureDRS = false;
    std::vector<uint16_t> reference[2];
    unsigned failSignal = 0, rejectCount = 1;
    using Signal = HRESULT(STDMETHODCALLTYPE*)(ID3D12CommandQueue*,ID3D12Fence*,UINT64);
    inline static Signal originalSignal = nullptr;
    inline static unsigned rejectSignal = 0, remaining = 0;
    static HRESULT STDMETHODCALLTYPE signal(ID3D12CommandQueue* q, ID3D12Fence* f, UINT64 value) {
        if (remaining && value == rejectSignal) {
            --remaining;
            std::printf("INJECT signal=%u\n", unsigned(value));
            return E_FAIL;
        }
        return originalSignal(q, f, value);
    }
    template<class Invoke>
    void reject(unsigned value, Invoke invoke, unsigned count = 1) {
        // Override only this queue, for precisely the call under test.
        auto& table = *reinterpret_cast<void***>(queue.Get());
        void** saved = table;
        void* local[19];
        std::memcpy(local, saved, sizeof(local));
        originalSignal = reinterpret_cast<Signal>(local[14]);
        rejectSignal = value;
        remaining = count;
        local[14] = reinterpret_cast<void*>(&signal);
        table = local;
        invoke();
        table = saved;
        need(!remaining, "requested queue failure did not run");
    }
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12CommandQueue> queue;
    ComPtr<ID3D12CommandAllocator> allocator;
    ComPtr<ID3D12GraphicsCommandList> list;
    ComPtr<ID3D12Fence> fence;
    ComPtr<ID3D12DescriptorHeap> rtv;
    Resource output, readback;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT layout{};
    UINT64 span = 0;
    HMODULE loader = LoadLibraryW(L"amd_fidelityfx_loader_dx12.dll");
    PfnFfxDispatch dispatch = nullptr;
    PfnFfxDestroyContext destroy = nullptr;
    PfnWfFsr4Status status = nullptr;
    ffxContext context = nullptr;
    ffxCreateContextDescUpscale desc{};
    ffxCreateBackendDX12Desc backend{};
    ffxOverrideVersion version{};

    void restart() {
        check(device->GetDeviceRemovedReason(), "device after failure");
        need(!destroy(&context, nullptr), "destroy failed context");
        context = nullptr;
        auto create = reinterpret_cast<PfnFfxCreateContext>(GetProcAddress(loader, "ffxCreateContext"));
        need(create && backend.device == device.Get() && !create(&context, &desc.header, nullptr) &&
             context, "recreate on same device");
        std::puts("RESTART same_device=1");
    }

    void verifyQueries(PfnFfxQuery query) {
        ffxQueryDescGetVersions q{};
        q.header.type = FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
        q.createDescType = FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE;
        q.device = device.Get();
        uint64_t count = 0, ids[] = {17, 29};
        const char* names[] = {nullptr, nullptr};
        q.outputCount = &count;
        q.versionIds = ids;
        q.versionNames = names;
        need(!query(nullptr, &q.header) && count >= 2 && ids[0] == 17 && ids[1] == 29 &&
             !names[0] && !names[1], "version count with zero capacity");
        count = 1;
        need(!query(nullptr, &q.header) && count == 1 && ids[0] == wfFsr4VersionId &&
             names[0] && ids[1] == 29 && !names[1], "one version fits");
        q.versionIds = nullptr;
        names[0] = nullptr;
        need(!query(nullptr, &q.header) && count == 1 && names[0] && !names[1], "names only");
        for (unsigned order = 0; order < 3; ++order) {
            auto b = backend;
            auto v = version;
            b.header.pNext = order == 1 ? &v.header : nullptr;
            v.header.pNext = order == 2 ? &b.header : nullptr;
            auto* next = order == 1 ? &b.header : &v.header;
            for (bool native : {false,true}) {
                uint32_t rw = 0, rh = 0;
                ffxQueryDescUpscaleGetRenderResolutionFromQualityMode r{};
                r.header = {FFX_API_QUERY_DESC_TYPE_UPSCALE_GETRENDERRESOLUTIONFROMQUALITYMODE, next};
                r.displayWidth = 1920;
                r.displayHeight = 1080;
                r.qualityMode = native ? FFX_UPSCALE_QUALITY_MODE_NATIVEAA : FFX_UPSCALE_QUALITY_MODE_QUALITY;
                r.pOutRenderWidth = &rw;
                r.pOutRenderHeight = &rh;
                need(!query(nullptr, &r.header) && rw == (native ? 1920u : 1280u) &&
                     rh == (native ? 1080u : 720u), "global Lite quality query");
                need(r.header.pNext == next && v.versionId == wfFsr4VersionId &&
                     b.header.pNext == (order == 1 ? &v.header : nullptr) &&
                     v.header.pNext == (order == 2 ? &b.header : nullptr), "query chain changed");
            }
        }
        std::puts("QUERIES versions=3 resolution=6");
    }

    Resource texture(UINT w, UINT h, DXGI_FORMAT format, bool target = true) {
        D3D12_RESOURCE_DESC d{};
        d.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
        d.Width = w;
        d.Height = h;
        d.MipLevels = d.DepthOrArraySize = d.SampleDesc.Count = 1;
        d.Format = format;
        d.Flags = target ? D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET : D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_DEFAULT;
        Resource r;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &d,
            target ? D3D12_RESOURCE_STATE_RENDER_TARGET : D3D12_RESOURCE_STATE_UNORDERED_ACCESS,
            nullptr, IID_PPV_ARGS(&r)), "texture");
        return r;
    }

    void start(UINT w, UINT h, UINT rw, UINT rh, bool dynamic) {
        check(D3D12CreateDevice(nullptr, D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&device)), "D3D12 device");
        image(GetModuleHandleW(L"d3d12.dll"), "d3d12");
        image(loader, "loader");
        D3D12_COMMAND_QUEUE_DESC q{};
        check(device->CreateCommandQueue(&q, IID_PPV_ARGS(&queue)), "queue");
        check(device->CreateCommandAllocator(q.Type, IID_PPV_ARGS(&allocator)), "allocator");
        check(device->CreateCommandList(0, q.Type, allocator.Get(), nullptr, IID_PPV_ARGS(&list)), "list");
        check(list->Close(), "initial close");
        check(device->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)), "fence");
        D3D12_DESCRIPTOR_HEAP_DESC views{};
        views.Type = D3D12_DESCRIPTOR_HEAP_TYPE_RTV;
        views.NumDescriptors = 4;
        check(device->CreateDescriptorHeap(&views, IID_PPV_ARGS(&rtv)), "RTV heap");
        output = texture(w, h, DXGI_FORMAT_R16G16B16A16_FLOAT, false);
        auto out = output->GetDesc();
        device->GetCopyableFootprints(&out, 0, 1, 0, &layout, nullptr, nullptr, &span);
        D3D12_HEAP_PROPERTIES heap{};
        heap.Type = D3D12_HEAP_TYPE_READBACK;
        D3D12_RESOURCE_DESC buf{};
        buf.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        buf.Width = span;
        buf.Height = buf.MipLevels = buf.DepthOrArraySize = buf.SampleDesc.Count = 1;
        buf.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        check(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buf,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&readback)), "readback");

        auto create = reinterpret_cast<PfnFfxCreateContext>(GetProcAddress(loader, "ffxCreateContext"));
        auto query = reinterpret_cast<PfnFfxQuery>(GetProcAddress(loader, "ffxQuery"));
        dispatch = reinterpret_cast<PfnFfxDispatch>(GetProcAddress(loader, "ffxDispatch"));
        destroy = reinterpret_cast<PfnFfxDestroyContext>(GetProcAddress(loader, "ffxDestroyContext"));
        status = reinterpret_cast<PfnWfFsr4Status>(GetProcAddress(loader, "wfFsr4GetContextStatus"));
        need(create && query && dispatch && destroy && status, "Lite loader exports");
        version.header.type = FFX_API_DESC_TYPE_OVERRIDE_VERSION;
        version.versionId = wfFsr4VersionId;
        backend.header = {FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12, &version.header};
        backend.device = device.Get();
        verifyQueries(query);
        if (automatic) {
            wchar_t value[2]{};
            need(GetEnvironmentVariableW(L"HEDERA_FSR4_AUTOMATIC", value, 2) == 1 && value[0] == L'1',
                 "Wine did not select the adapter automatically");
            backend.header.pNext = nullptr;
            std::puts("AUTOMATIC no_version_override");
        }
        desc.header = {FFX_API_CREATE_CONTEXT_DESC_TYPE_UPSCALE, &backend.header};
        desc.flags = FFX_UPSCALE_ENABLE_HIGH_DYNAMIC_RANGE;
        if (inverted) desc.flags |= FFX_UPSCALE_ENABLE_DEPTH_INVERTED;
        if (dynamic) desc.flags |= FFX_UPSCALE_ENABLE_DYNAMIC_RESOLUTION;
        desc.maxUpscaleSize = {w, h};
        desc.maxRenderSize = {rw, rh};
        auto rc = create(&context, &desc.header, nullptr);
        std::printf("CREATE rc=%u output=%ux%u dynamic=%u\n", unsigned(rc), w, h, unsigned(dynamic));
        need(!rc && context, "FFX create");
        ffxQueryGetProviderVersion active{};
        active.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
        need(!query(&context, &active.header) && active.versionId == wfFsr4VersionId, "Lite provider identity");
    }

    void frame(UINT n, UINT rw, UINT rh) {
        check(allocator->Reset(), "allocator reset");
        check(list->Reset(allocator.Get(), nullptr), "list reset");
        // Replay the same two DRS frames with equivalent gain, then hold
        // exposure or preExposure fixed. Retain the first pair for RGB checks.
        const unsigned phase = (n - 1) % 2;
        const bool hasExposure = recovery || exposureDRS;
        float exposure = recovery && n == 2 ? -1.f : 1.f, pre = 1.f;
        if (exposureDRS) {
            need(n <= 8, "unexpected exposure frame");
            constexpr float values[][2] = {{.25f,1}, {4,1}, {.5f,2}, {2,.5f},
                                           {.75f,2}, {.75f,.5f}, {.5f,1}, {2,1}};
            exposure = values[n-1][0];
            pre = values[n-1][1];
        }
        // Change actual resource sizes as well as dispatch extents. A constant
        // color with an alternating red channel makes stale readbacks detectable.
        Resource inputs[] = {texture(rw, rh, DXGI_FORMAT_R16G16B16A16_FLOAT),
                             texture(rw, rh, DXGI_FORMAT_R32_FLOAT),
                             texture(rw, rh, DXGI_FORMAT_R16G16_FLOAT),
                             hasExposure ? texture(1, 1, DXGI_FORMAT_R32_FLOAT) : Resource{}};
        // The last DRS frame repeats frame 4 with an explicit history reset.
        const bool repeat = n == 5 && !failSignal && !exposureDRS;
        const bool high = !repeat && n % 2;
        const float clears[][4] = {{high ? .75f : .25f, .5f, .125f, 1}, {inverted ? 1.f : 0.f}, {}, {exposure}};
        auto handle = rtv->GetCPUDescriptorHandleForHeapStart();
        for (int i = 0; i < (hasExposure ? 4 : 3); ++i) {
            device->CreateRenderTargetView(inputs[i].Get(), nullptr, handle);
            list->ClearRenderTargetView(handle, clears[i], 0, nullptr);
            handle.ptr += device->GetDescriptorHandleIncrementSize(D3D12_DESCRIPTOR_HEAP_TYPE_RTV);
        }
        ffxDispatchDescUpscale x{};
        x.header.type = FFX_API_DISPATCH_DESC_TYPE_UPSCALE;
        x.commandList = list.Get();
        x.color = ffxApiGetResourceDX12(inputs[0].Get(), FFX_API_RESOURCE_STATE_RENDER_TARGET);
        x.depth = ffxApiGetResourceDX12(inputs[1].Get(), FFX_API_RESOURCE_STATE_RENDER_TARGET);
        x.motionVectors = ffxApiGetResourceDX12(inputs[2].Get(), FFX_API_RESOURCE_STATE_RENDER_TARGET);
        // Negative exposure is only discovered in the native callback, after
        // the D3D12 copies have already been recorded.
        if (hasExposure) x.exposure = ffxApiGetResourceDX12(inputs[3].Get(), FFX_API_RESOURCE_STATE_RENDER_TARGET);
        x.output = ffxApiGetResourceDX12(output.Get(), FFX_API_RESOURCE_STATE_UNORDERED_ACCESS);
        x.renderSize = {rw, rh};
        x.upscaleSize = desc.maxUpscaleSize;
        x.motionVectorScale = {float(rw), float(rh)};
        x.frameTimeDelta = 16;
        x.preExposure = pre;
        x.viewSpaceToMetersFactor = x.cameraFovAngleVertical = 1;
        x.cameraNear = .1f;
        x.cameraFar = 100;
        x.reset = n == 1 || repeat || (failSignal && n == 4) || (exposureDRS && !phase);
        x.enableSharpening = !high;
        x.sharpness = .5f;
        auto original = context;
        ffxReturnCode_t rc{};
        if (failSignal == 2 && n == 4) {
            // Reject the first attempt to replace the lost marker too. The
            // original provider must still work without retiring the split.
            reject(2, [&] { rc = dispatch(&context, &x.header); });
        } else {
            rc = dispatch(&context, &x.header);
        }
        WfFsr4Status s{};
        need(context == original && !status(&context, &s), "same FFX context and telemetry");
        const bool restarted = failSignal && n >= 4;
        const bool stock = nativeAA || ((recovery || failSignal) && n == 3) || (failSignal == 2 && n == 4);
        const unsigned total = restarted ? n - 3 : n;
        const unsigned originals = restarted ? unsigned(failSignal == 2) : unsigned(stock);
        const bool expected = s.backend == (stock ? 0u : 4u) && s.originalDispatches == originals &&
                              s.fsr4Dispatches == total - originals;
        if (rc || !expected)
            std::fprintf(stderr, "FAIL dispatch=%u backend=%u reason=%.192s\n", unsigned(rc), s.backend, s.reason);
        need(!rc && expected, "unexpected provider");
        if (restarted) std::printf("RESTART frame=%u provider=%s\n", n, stock ? "original" : "Lite");
        else if (stock) std::puts(nativeAA ? "NATIVE_AA provider=original" : "RECOVERY provider=original");

        D3D12_RESOURCE_BARRIER b{};
        b.Transition = {output.Get(), 0, D3D12_RESOURCE_STATE_UNORDERED_ACCESS, D3D12_RESOURCE_STATE_COPY_SOURCE};
        list->ResourceBarrier(1, &b);
        D3D12_TEXTURE_COPY_LOCATION src{}, dst{};
        src.pResource = output.Get();
        src.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        dst.pResource = readback.Get();
        dst.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        dst.PlacedFootprint = layout;
        list->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
        b.Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE;
        b.Transition.StateAfter = D3D12_RESOURCE_STATE_UNORDERED_ACCESS;
        list->ResourceBarrier(1, &b);
        check(list->Close(), "list close");
        ID3D12CommandList* batch[] = {list.Get()};
        if (failSignal && n == 2) {
            // A sentinel must be overwritten by the game's continuation.
            void* p = nullptr;
            D3D12_RANGE empty{}, first{0,8};
            check(readback->Map(0, &empty, &p), "map sentinel");
            std::memset(p, 0, 8);
            readback->Unmap(0, &first);
            reject(failSignal, [&] { queue->ExecuteCommandLists(1, batch); }, rejectCount);
        } else {
            queue->ExecuteCommandLists(1, batch);
        }
        check(queue->Signal(fence.Get(), n), "queue signal");
        check(fence->SetEventOnCompletion(n, nullptr), "queue wait");
        need(fence->GetCompletedValue() == n, "completed fence");
        void* data = nullptr;
        D3D12_RANGE read{0, SIZE_T(span)}, written{};
        check(readback->Map(0, &read, &data), "map output");
        auto fp = layout.Footprint;
        unsigned bad = 0, mixed = 0, peak = 0;
        unsigned changed = 0;
        if (exposureDRS && n <= 2) reference[phase].resize(size_t(fp.Width) * fp.Height * 3);
        for (UINT y = 0; y < fp.Height; ++y) {
            auto pixel = reinterpret_cast<const uint16_t*>(static_cast<BYTE*>(data) + y * fp.RowPitch);
            for (UINT x = 0; x < fp.Width; ++x, pixel += 4) {
                bool invalid = !pixel[0] || pixel[0] >= 0x7c00 || !pixel[1] || pixel[1] >= 0x7c00 ||
                               !pixel[2] || pixel[2] >= 0x7c00 || pixel[3] != 0x3c00;
                if (recovery && n == 2)
                    invalid |= pixel[0] != 0x3400 || pixel[1] != 0x3800 || pixel[2] != 0x3000;
                if (exposureDRS) {
                    auto ref = reference[phase].data() + (size_t(y)*fp.Width + x)*3;
                    if (n <= 2) std::memcpy(ref, pixel, 6);
                    else changed += std::memcmp(ref, pixel, 6) != 0;
                }
                bool previous = (pixel[0] >= 0x3800) != high;
                if (invalid && !bad)
                    std::fprintf(stderr, "PIXEL %u,%u rgba16=%04x,%04x,%04x,%04x\n",
                                 x, y, pixel[0], pixel[1], pixel[2], pixel[3]);
                bad += invalid;
                mixed += previous;
                if (previous && pixel[0] > peak) peak = pixel[0];
            }
        }
        readback->Unmap(0, &written);
        if (exposureDRS)
            std::printf("GAIN frame=%u exposure=%.2f pre=%.2f changed=%u\n", n, exposure, pre, changed);
        std::printf("OUTPUT frame=%u input=%ux%u invalid=%u mixed=%u peak=%u\n", n, rw, rh, bad, mixed, peak);
        need(!bad, "output pixels");
    }
};

int main(int argc, char** argv) {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    try {
        need(argc >= 8 && argc % 2 == 0, "output width, height, dynamic, max render width, height, input pairs");
        Test test;
        const int mode = std::atoi(argv[3]);
        test.recovery = mode == 2;
        test.nativeAA = mode == 4;
        test.automatic = mode == 7;
        test.exposureDRS = mode == 8;
        if (mode == 5 || mode == 6) test.failSignal = mode - 4;
        if (mode == 9) { test.failSignal = 1; test.rejectCount = 2; }
        test.inverted = mode != 3;
        std::printf("DEPTH inverted=%u\n", unsigned(test.inverted));
        test.start(std::atoi(argv[1]), std::atoi(argv[2]), std::atoi(argv[4]), std::atoi(argv[5]),
                   mode == 1 || mode == 3 || test.exposureDRS);
        for (int i = 6; i < argc; i += 2)
            test.frame((i - 4) / 2, std::atoi(argv[i]), std::atoi(argv[i + 1]));
        if (test.failSignal) {
            test.restart();
            test.frame(4, test.desc.maxRenderSize.width, test.desc.maxRenderSize.height);
            test.frame(5, test.desc.maxRenderSize.width, test.desc.maxRenderSize.height);
        }
        need(!test.destroy(&test.context, nullptr), "FFX destroy");
        FreeLibrary(test.loader);
        std::puts("PASS lite_wine_extents");
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "FAIL %s\n", e.what());
        return 1;
    }
}
