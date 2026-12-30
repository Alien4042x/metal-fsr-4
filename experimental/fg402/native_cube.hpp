#pragma once
#include "fsr_frame_generation_bridge.hpp"

// Model a game that owns the AMD swapchain and requests analytical FG.
// The provider can change during Prepare, so query it inside each callback.
struct SceneFrameGeneration final : FrameGenerationBridge {
    static constexpr bool nativeProxyTest = true, hudlessTest = true;
    inline static SceneFrameGeneration* instance = nullptr;
    PfnFfxDispatch sdkDispatch = nullptr;
    const wchar_t* dll = nullptr;
    bool legacyCamera = false;
    bool cameraGap = false;
    bool manual = false;

    ffxReturnCode_t prepareLegacyCamera(ffxContext* ctx, const ffxDispatchDescFrameGenerationPrepareV2& p) {
        // Deathground passes the original Prepare descriptor with a separate
        // CameraInfo in the extension chain, rather than a PrepareV2.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
        ffxDispatchDescFrameGenerationPrepareCameraInfo camera{};
        ffxDispatchDescFrameGenerationPrepare legacy{};
#pragma clang diagnostic pop
        camera.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_CAMERAINFO;
        for (unsigned i = 0; i < 3; ++i) {
            camera.cameraPosition[i] = p.cameraPosition[i];
            camera.cameraRight[i] = p.cameraRight[i];
            camera.cameraForward[i] = p.cameraForward[i];
            camera.cameraUp[i] = p.cameraUp[i];
        }
        const bool gap = cameraGap && p.frameID == 4;
        legacy.header = {FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE, gap ? nullptr : &camera.header};
        if (gap) fputs("NATIVE_CAMERA_GAP frame=4\n", stderr);
        legacy.frameID = p.frameID;
        legacy.commandList = p.commandList;
        legacy.renderSize = p.renderSize;
        legacy.jitterOffset = p.jitterOffset;
        legacy.motionVectorScale = p.motionVectorScale;
        legacy.frameTimeDelta = p.frameTimeDelta;
        legacy.unused_reset = p.reset;
        legacy.cameraNear = p.cameraNear;
        legacy.cameraFar = p.cameraFar;
        legacy.cameraFovAngleVertical = p.cameraFovAngleVertical;
        legacy.viewSpaceToMetersFactor = p.viewSpaceToMetersFactor;
        legacy.depth = p.depth;
        legacy.motionVectors = p.motionVectors;
        const auto rc = sdkDispatch(ctx, &legacy.header);
        fprintf(stderr, "NATIVE_LEGACY_CAMERA frame=%llu rc=%u\n", (unsigned long long)p.frameID, unsigned(rc));
        return rc;
    }

    static ffxReturnCode_t observe(ffxContext* ctx, const ffxDispatchDescHeader* desc) {
        auto& self = *instance;
        if (self.legacyCamera && desc->type == FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2)
            return self.prepareLegacyCamera(ctx, *reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc));
        const auto rc = self.sdkDispatch(ctx, desc);
        if (desc->type == FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION) {
            const auto& fg = *reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
            ffxQueryGetProviderVersion version{};
            version.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
            const auto queryRc = self.query(ctx, &version.header);
            fprintf(stderr, "%s id=%llu rc=%u generated=%u query=%u provider=%s\n",
                   self.manual ? "NATIVE_MANUAL" : "NATIVE_CALLBACK",
                   (unsigned long long)fg.frameID, unsigned(rc), fg.numGeneratedFrames,
                   unsigned(queryRc), version.versionName ? version.versionName : "unknown");
        }
        return rc;
    }

#ifdef WF_CUBE_STANDALONE_316
    // Act as an older SDK client. This descriptor belongs to the test, not
    // to the upgrade adapter, which must keep the original swapchain intact.
    IDXGISwapChain4* wrapSwap(IDXGISwapChain4*& chain, ID3D12CommandQueue* queue) {
        auto result = FrameGenerationBridge::wrapSwap(chain, queue,
            FFX_FRAMEGENERATION_SWAPCHAIN_DX12_MAKE_VERSION(3, 1, 6));
        ffxQueryGetProviderVersion version{};
        version.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
        need(!query(&swapContext, &version.header) && version.versionName &&
             !strcmp(version.versionName, "3.1.6"), "expected game swapchain 3.1.6");
        fprintf(stderr, "NATIVE_SWAP version=%s\n", version.versionName);
        return result;
    }
#endif

    void init(ID3D12Device* device) {
        ffxCreateContextDescFrameGeneration desc{};
        desc.flags = FFX_FRAMEGENERATION_ENABLE_DEPTH_INVERTED;
        desc.displaySize = {::W, ::H};
        desc.maxRenderSize = {RW, RH};
        desc.backBufferFormat = FFX_API_SURFACE_FORMAT_R8G8B8A8_UNORM;
        legacyCamera = GetEnvironmentVariableW(L"WF_CUBE_LEGACY_CAMERA", nullptr, 0) > 0;
        cameraGap = GetEnvironmentVariableW(L"WF_CUBE_CAMERA_GAP", nullptr, 0) > 0;
        manual = GetEnvironmentVariableW(L"WF_CUBE_NULL_GENERATION_CALLBACK", nullptr, 0) > 0;
        dll = GetEnvironmentVariableW(L"WF_CUBE_DIRECT_FG", nullptr, 0)
            ? L"amd_fidelityfx_framegeneration_dx12.dll" : L"amd_fidelityfx_loader_dx12.dll";
        FrameGenerationBridge::init(device, desc, dll, GetEnvironmentVariableW(L"WF_CUBE_SDK_ASYNC", nullptr, 0) > 0);
        need(legacyCameraSupported, "expected game FG 3.1.6");
        auto dxgi = GetModuleHandleW(L"dxgi.dll");
        need(dxgi && GetProcAddress(dxgi, "CreateDXGIFactory1"), "missing DXGI module");
        fprintf(stderr, "NATIVE_ROUTE automatic_dxgi=%u\n",
               unsigned(GetProcAddress(dxgi, "WfFgPrepareNativeTranslation") != nullptr));
        instance = this;
        sdkDispatch = dispatch;
        dispatch = observe;
    }

    static ffxReturnCode_t observePresent(ffxCallbackDescFrameGenerationPresent* p, void* user) {
        if (!p || user != instance) return FFX_API_RETURN_ERROR_PARAMETER;
        const auto rc = FrameGenerationBridge::present(p, static_cast<FrameGenerationBridge*>(instance));
        fprintf(stderr, "NATIVE_PRESENT id=%llu generated=%u rc=%u\n",
               (unsigned long long)p->frameID, unsigned(p->isGeneratedFrame), unsigned(rc));
        return rc;
    }

    void registerUi(FfxApiResource ui, uint32_t flags) {
        // The manual game path supplies a present callback instead of a UI texture.
        if (!manual) FrameGenerationBridge::registerUi(ui, flags);
    }

    // Follow the SDK sample's non-callback mode. The game records generation
    // explicitly on its AMD swapchain's list. Present submits the list.
    void manualGeneration(ffxDispatchDescFrameGenerationPrepareV2 pre) {
        if (!enabledLast) drain();
        ffxConfigureDescFrameGeneration cfg{};
        cfg.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
        cfg.swapChain = swap;
        cfg.presentCallback = observePresent;
        cfg.presentCallbackUserContext = this;
        cfg.frameGenerationEnabled = true;
        cfg.allowAsyncWorkloads = asyncWorkloads;
        cfg.generationRect = {0, 0, int(W), int(H)};
        cfg.frameID = frames;
        // Keep both generation pointers, HUDLessColor and flags zero. The SDK
        // must notify the existing swapchain to accept the manual command list.
        const auto rc = configure(&context, &cfg.header);
        fprintf(stderr, "NATIVE_CONFIG id=%u callback=%u user=%u present=%u flags=%u rc=%u\n", frames,
               unsigned(cfg.frameGenerationCallback != nullptr), unsigned(cfg.frameGenerationCallbackUserContext != nullptr),
               unsigned(cfg.presentCallback != nullptr), cfg.flags, unsigned(rc));
        need(!rc, "manual game configure");
        pre.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2;
        pre.frameID = frames;
        pre.reset = pre.reset || !enabledLast;
        need(!dispatch(&context, &pre.header), "manual game prepare");

        ffxDispatchDescFrameGeneration fg{};
        fg.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION;
        fg.frameID = frames;
        fg.reset = pre.reset;
        fg.numGeneratedFrames = 1;
        fg.generationRect = cfg.generationRect;
        fg.backbufferTransferFunction = FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB;
        ffxQueryDescFrameGenerationSwapChainInterpolationCommandListDX12 commands{};
        commands.header.type = FFX_API_QUERY_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_INTERPOLATIONCOMMANDLIST_DX12;
        commands.pOutCommandList = &fg.commandList;
        need(!query(&swapContext, &commands.header) && fg.commandList, "manual interpolation list");
        ffxQueryDescFrameGenerationSwapChainInterpolationTextureDX12 target{};
        target.header.type = FFX_API_QUERY_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_INTERPOLATIONTEXTURE_DX12;
        target.pOutTexture = &fg.outputs[0];
        need(!query(&swapContext, &target.header) && fg.outputs[0].resource, "manual interpolation target");
        ID3D12Resource* buffer = nullptr;
        check(swap->GetBuffer(swap->GetCurrentBackBufferIndex(), IID_PPV_ARGS(&buffer)), "manual backbuffer");
        fg.presentColor = ffxApiGetResourceDX12(buffer, FFX_API_RESOURCE_STATE_PRESENT);
        const auto result = dispatch(&context, &fg.header);
        buffer->Release();
        need(!result, "manual game generate");
        enabledLast = true;
        ++frames;
    }

    void recreate() {
        drain();
        ffxConfigureDescFrameGeneration off{};
        off.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
        off.swapChain = swap;
        need(!configure(&context, &off.header), "disable before recreating game FG");
        drain();
        need(!destroy(&context, nullptr), "destroy old game FG");
        context = nullptr;
        // Keep the game-owned swapchain and queue alive across the change.
        auto* device = providerDevice;
        const auto options = providerOptions;
        const auto originalModule = module;
        FrameGenerationBridge::init(device, options, dll, asyncWorkloads);
        device->Release();
        enabledLast = false;
        need(legacyCameraSupported && dispatch == observe && module == originalModule, "expected new game FG context");
        fprintf(stderr, "NATIVE_RECREATED frame=%u\n", frames);
    }

    void run(ID3D12GraphicsCommandList* list, ID3D12Resource* depth, ID3D12Resource* motion,
             float jx, float jy, float dt, bool reset, ID3D12Resource* clean = nullptr) {
        need(clean != nullptr, "expected native HUD-less color");
        if (frames == 0) {
            auto loader = GetModuleHandleW(SceneFFX::providerDll);
            need(loader && GetProcAddress(loader, "wfFsr4GetContextStatus"), "missing test loader");
        }
        if (frames == 4 && GetEnvironmentVariableW(L"WF_CUBE_RECREATE", nullptr, 0))
            recreate();
        ffxDispatchDescFrameGenerationPrepareV2 pre{};
        pre.commandList = list;
        pre.renderSize = {RW, RH};
        pre.jitterOffset = {jx, jy};
        pre.motionVectorScale = {float(RW), float(RH)};
        pre.frameTimeDelta = dt;
        pre.reset = reset;
        pre.cameraNear = .1f;
        pre.cameraFar = 100;
        pre.cameraFovAngleVertical = 2 * atanf(1 / 1.8f);
        pre.viewSpaceToMetersFactor = 1;
        pre.depth = ffxApiGetResourceDX12(depth);
        pre.motionVectors = ffxApiGetResourceDX12(motion);
        // Cube rotates the mesh; the observer stays at the origin.
        pre.cameraRight[0] = pre.cameraUp[1] = pre.cameraForward[2] = 1;
        if (manual) return manualGeneration(pre);
        prepare(pre, true, nullptr, nullptr,
                ffxApiGetResourceDX12(clean, FFX_API_RESOURCE_STATE_COMPUTE_READ));
    }
};
