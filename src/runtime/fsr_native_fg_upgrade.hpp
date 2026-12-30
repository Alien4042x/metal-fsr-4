#pragma once

#include <atomic>
#include <cstdio>
#include <cstring>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include "fsr_fg_camera_input.hpp"
#include "../bridge/fg_package.hpp"
#include "../vendor/fsr-sdk/framegeneration/include/dx12/ffx_api_framegeneration_dx12.h"

// WineForge-Internal: fsr4/game-owned-fg-upgrade-v1.
// The game retains its original context handle, swapchain and callbacks.
class FsrNativeFgUpgrade {
    using PrepareTranslation = BOOL(WINAPI*)(ID3D12Device*, HMODULE);
    using SetTranslationScope = BOOL(WINAPI*)(BOOL);
    using BeginGraph = BOOL(WINAPI*)(void*, ID3D12Device*, ID3D12CommandQueue*, const wchar_t*);
    using DispatchGraph = ffxReturnCode_t(WINAPI*)(void*, ffxContext*, const ffxDispatchDescHeader*);
    using EndGraph = void(WINAPI*)(void*);

    struct Api {
        PfnFfxCreateContext create;
        PfnFfxDestroyContext destroy;
        PfnFfxConfigure configure;
        PfnFfxQuery query;
        PfnFfxDispatch dispatch;
        SetTranslationScope scope = nullptr;
    };

    struct TranslationScope {
        SetTranslationScope set;
        BOOL previous;

        explicit TranslationScope(SetTranslationScope fn) : set(fn), previous(fn ? fn(TRUE) : FALSE) {}
        ~TranslationScope() { if (set) set(previous); }
    };

    struct Context {
        std::mutex mutex;
        ffxContext original = nullptr;
        ffxContext ml = nullptr;
        ffxContext swap = nullptr;
        ID3D12CommandQueue* gameQueue = nullptr;
        bool ownsGraph = false;
        std::atomic<bool> usingMl{false};
        std::atomic<unsigned> translatedReports{0};
        ffxCreateContextDescFrameGeneration options{};
        ffxCreateBackendDX12Desc backend{};
        ffxCreateContextDescFrameGenerationVersion abi{};
        ffxOverrideVersion version{};
        ffxConfigureDescFrameGeneration config{};
        std::optional<ffxAllocationCallbacks> allocator;
        bool configured = false;
        std::atomic<bool> rejected{false};
    };

    Api original;
    Api translated{};
    HMODULE bundledProvider = nullptr;
    PrepareTranslation prepareTranslation = nullptr;
    BeginGraph beginGraph = nullptr;
    DispatchGraph dispatchGraph = nullptr;
    EndGraph endGraph = nullptr;
    std::wstring metalPath;
    std::once_flag discoverPackage;
    std::mutex registry;
    std::unordered_map<ffxContext, std::shared_ptr<Context>> contexts;
    struct Swap {
        IDXGISwapChain4* chain;
        ID3D12CommandQueue* queue;
    };
    std::unordered_map<ffxContext, Swap> swapchains;

    std::shared_ptr<Context> find(ffxContext* context) {
        if (!context || !*context) return {};
        std::lock_guard<std::mutex> lock(registry);
        auto found = contexts.find(*context);
        return found == contexts.end() ? nullptr : found->second;
    }

    ffxContext findSwap(void* swapchain, ID3D12CommandQueue*& queue) {
        std::lock_guard<std::mutex> lock(registry);
        for (auto& pair : swapchains) if (pair.second.chain == swapchain) {
            queue = pair.second.queue;
            return pair.first;
        }
        return nullptr;
    }

    void loadPackage() {
        const auto directory = wfFgPackage::directory();
        if (directory.empty()) return;
        constexpr DWORD flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32;
        const auto providerPath = directory + L"amd_fidelityfx_framegeneration_dx12.dll";
        metalPath = L"\\??\\" + directory + L"metal-fg.dylib";
        auto helper = wfFgPackage::helper(directory);
        if (!helper) return;
        const auto prepare = reinterpret_cast<PrepareTranslation>(GetProcAddress(helper, "WfFgPrepareNativeTranslation"));
        const auto scope = reinterpret_cast<SetTranslationScope>(GetProcAddress(helper, "WfFgSetNativeTranslationScope"));
        const auto begin = reinterpret_cast<BeginGraph>(GetProcAddress(helper,"WfFgBeginNativeGraph"));
        const auto dispatch = reinterpret_cast<DispatchGraph>(GetProcAddress(helper,"WfFgDispatchNativeGraph"));
        const auto end = reinterpret_cast<EndGraph>(GetProcAddress(helper,"WfFgEndNativeGraph"));
        // A translation-only DXGI would run all 191 passes in D3D12.
        auto provider = prepare && scope && begin && dispatch && end
            ? LoadLibraryExW(providerPath.c_str(), nullptr, flags) : nullptr;
        if (provider) {
            Api api{
                reinterpret_cast<PfnFfxCreateContext>(GetProcAddress(provider, "ffxCreateContext")),
                reinterpret_cast<PfnFfxDestroyContext>(GetProcAddress(provider, "ffxDestroyContext")),
                reinterpret_cast<PfnFfxConfigure>(GetProcAddress(provider, "ffxConfigure")),
                reinterpret_cast<PfnFfxQuery>(GetProcAddress(provider, "ffxQuery")),
                reinterpret_cast<PfnFfxDispatch>(GetProcAddress(provider, "ffxDispatch")),
                scope
            };
            if (api.create && api.destroy && api.configure && api.query && api.dispatch) {
                // The scoped shader hook may remain installed as long as Wine runs.
                translated = api;
                bundledProvider = provider;
                prepareTranslation = prepare;
                beginGraph = begin;
                dispatchGraph = dispatch;
                endGraph = end;
                return;
            }
            FreeLibrary(provider);
        }
        FreeLibrary(helper);
    }

    bool useBundled(const Context& state) {
        ffxQueryGetProviderVersion swapVersion{};
        swapVersion.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
        auto swap = state.swap;
        // Only use swapchains tested with a separate ML provider. The
        // game owns the ABI descriptor and its original swapchain context.
        if (original.query(&swap, &swapVersion.header) || !swapVersion.versionName) return false;
        const auto* version = swapVersion.versionName;
        if (strcmp(version, "3.1.7") && strcmp(version, "3.1.6")) return false;
        std::call_once(discoverPackage, [this] { loadPackage(); });
        return prepareTranslation && prepareTranslation(state.backend.device, bundledProvider);
    }

    template<typename Function, typename Desc>
    ffxReturnCode_t call(Context& state, bool useMl, Function Api::* method, Desc* desc) const {
        auto handle = useMl ? state.ml : state.original;
        const auto& api = useMl ? translated : original;
        TranslationScope scope(api.scope);
        return (api.*method)(&handle, desc);
    }

    bool createMl(Context& state) {
        // The embedded Metal dispatch grids and shared UAV are specific to
        // this output size. Other resolutions keep the game's provider.
        if (state.options.displaySize.width != 3440 || state.options.displaySize.height != 1440 ||
            !state.gameQueue || !state.config.frameGenerationCallback) return false;
        if (!useBundled(state)) return false;
        TranslationScope scope(translated.scope);
        uint64_t ids[32]{};
        const char* names[32]{};
        uint64_t count = 0;
        ffxQueryDescGetVersions versions{};
        versions.header.type = FFX_API_QUERY_DESC_TYPE_GET_VERSIONS;
        versions.createDescType = FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION;
        versions.device = state.backend.device;
        versions.outputCount = &count;
        if (translated.query(nullptr, &versions.header) || !count || count > 32) return false;
        versions.versionIds = ids;
        versions.versionNames = names;
        if (translated.query(nullptr, &versions.header) || count > 32) return false;
        uint64_t selected = 0;
        for (uint64_t i = 0; i < count; ++i) {
            if (!names[i] || strcmp(names[i], "4.0.2")) continue;
            if (selected) return false;
            selected = ids[i];
        }
        if (!selected) return false;
        state.version.header = {FFX_API_DESC_TYPE_OVERRIDE_VERSION, nullptr};
        state.version.versionId = selected;
        state.abi.header = {FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION_VERSION, &state.version.header};
        state.abi.version = FFX_FRAMEGENERATION_VERSION;
        state.backend.header.pNext = &state.abi.header;
        state.options.header.pNext = &state.backend.header;
        const auto* allocator = state.allocator ? &*state.allocator : nullptr;
        if (!beginGraph(&state, state.backend.device, state.gameQueue, metalPath.c_str())) return false;
        state.ownsGraph = true;
        if (translated.create(&state.ml, &state.options.header, allocator) || !state.ml) return false;
        ffxQueryGetProviderVersion actual{};
        actual.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
        return !translated.query(&state.ml, &actual.header) && actual.versionId == selected;
    }

    // Frame generation callbacks can enter on another thread during the wait.
    ffxReturnCode_t drain(Context& state) {
        ffxDispatchDescFrameGenerationSwapChainWaitForPresentsDX12 wait{};
        wait.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_WAIT_FOR_PRESENTS_DX12;
        return original.dispatch(&state.swap, &wait.header);
    }

    ffxReturnCode_t disable(Context& state, bool useMl, bool detach = false) {
        auto off = state.config;
        off.frameGenerationEnabled = false;
        if (detach) {
            // The swapchain can outlive the effect and present original frames.
            off.presentCallback = nullptr;
            off.presentCallbackUserContext = nullptr;
            off.frameGenerationCallback = nullptr;
            off.frameGenerationCallbackUserContext = nullptr;
        }
        return call(state, useMl, &Api::configure, &off.header);
    }

    ffxReturnCode_t switchProvider(Context& state, bool useMl, bool* restored = nullptr) {
        const bool active = state.usingMl.load();
        if (active == useMl) return FFX_API_RETURN_OK;
        if (restored) *restored = true;
        auto rc = drain(state);
        if (rc) return rc;
        if (restored) *restored = false;
        rc = disable(state, active);
        if (rc) return rc;
        rc = call(state, useMl, &Api::configure, &state.config.header);
        if (rc) {
            const auto rollback = call(state, active, &Api::configure, &state.config.header);
            if (restored) *restored = !rollback;
            return rollback ? rollback : rc;
        }
        state.usingMl.store(useMl);
        return FFX_API_RETURN_OK;
    }

public:
    FsrNativeFgUpgrade(PfnFfxCreateContext create, PfnFfxDestroyContext destroy,
                       PfnFfxConfigure configure, PfnFfxQuery query, PfnFfxDispatch dispatch)
        : original{create, destroy, configure, query, dispatch} {}

    void created(ffxContext* context, const ffxCreateContextDescHeader* desc,
                 const ffxAllocationCallbacks* allocator) {
        if (!context || !*context) return;
        IDXGISwapChain4** swapchain = nullptr;
        ID3D12CommandQueue* queue = nullptr;
        switch (desc->type) {
        case FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_WRAP_DX12:
            swapchain = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainWrapDX12*>(desc)->swapchain;
            queue = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainWrapDX12*>(desc)->gameQueue;
            break;
        case FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_NEW_DX12:
            swapchain = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainNewDX12*>(desc)->swapchain;
            queue = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainNewDX12*>(desc)->gameQueue;
            break;
        case FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_FOR_HWND_DX12:
            swapchain = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainForHwndDX12*>(desc)->swapchain;
            queue = reinterpret_cast<const ffxCreateContextDescFrameGenerationSwapChainForHwndDX12*>(desc)->gameQueue;
            break;
        }
        if (swapchain && *swapchain) {
            std::lock_guard<std::mutex> lock(registry);
            swapchains.emplace(*context, Swap{*swapchain,queue});
            return;
        }
        if (desc->type != FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION ||
            (allocator && (!allocator->alloc || !allocator->dealloc))) return;
        const ffxCreateBackendDX12Desc* backend = nullptr;
        bool version = false, abi = false;
        unsigned count = 0;
        for (auto* node = desc->pNext; node; node = node->pNext) {
            if (++count > 3) return;
            if (node->type == FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12 && !backend)
                backend = reinterpret_cast<const ffxCreateBackendDX12Desc*>(node);
            else if (node->type == FFX_API_DESC_TYPE_OVERRIDE_VERSION && !version) version = true;
            else if (node->type == FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION_VERSION && !abi) abi = true;
            else return;
        }
        if (!backend || !backend->device) return;
        ffxQueryGetProviderVersion actual{};
        actual.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
        if (original.query(context, &actual.header) || !actual.versionName) return;
        // A game can recreate its effect with 4.0.1 while keeping the same swapchain.
        // The usual prepare and fallback checks still apply to the new context.
        const auto* name = actual.versionName;
        if (strcmp(name, "3.1") && strncmp(name, "3.1.", 4) && strcmp(name, "4.0.1")) return;
        auto state = std::make_shared<Context>();
        state->options = *reinterpret_cast<const ffxCreateContextDescFrameGeneration*>(desc);
        state->options.header.pNext = nullptr;
        state->backend = *backend;
        state->backend.header.pNext = nullptr;
        state->original = *context;
        if (allocator) state->allocator = *allocator;
        std::lock_guard<std::mutex> lock(registry);
        contexts.emplace(*context, std::move(state));
    }

    ffxReturnCode_t configureGame(ffxContext* context, const ffxConfigureDescHeader* desc) {
        auto state = find(context);
        if (!state) return original.configure(context, desc);
        std::lock_guard<std::mutex> lock(state->mutex);
        const auto* input = desc && desc->type == FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION && !desc->pNext
            ? reinterpret_cast<const ffxConfigureDescFrameGeneration*>(desc) : nullptr;
        ID3D12CommandQueue* queue = nullptr;
        const auto swap = input && !(input->flags & FFX_FRAMEGENERATION_FLAG_NO_SWAPCHAIN_CONTEXT_NOTIFY)
            ? findSwap(input->swapChain,queue) : nullptr;
        // An enabled effect without a generation callback owns its dispatch.
        // Leave that context with the game, including after reconfiguration.
        if (!swap || (input->frameGenerationEnabled && !input->frameGenerationCallback) ||
            (state->configured && state->swap != swap)) {
            const auto rc = switchProvider(*state, false);
            if (rc) return rc;
            state->rejected = true;
        }
        const bool active = state->usingMl.load();
        auto rc = call(*state, active, &Api::configure, desc);
        if (rc && active) {
            state->rejected = true;
            rc = switchProvider(*state, false);
            if (rc) return rc;
            fprintf(stderr, "FG_AUTO provider=original reason=ml_configuration\n");
            rc = original.configure(context, desc);
        }
        if (!rc) {
            state->configured = swap != nullptr;
            state->swap = swap;
            state->gameQueue = queue;
            if (swap) state->config = *input;
        }
        return rc;
    }

    ffxReturnCode_t dispatchGame(ffxContext* context, const ffxDispatchDescHeader* desc) {
        auto state = find(context);
        if (!state || !desc) return original.dispatch(context, desc);
        if (desc->type != FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE &&
            desc->type != FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2) {
            const bool active = state->usingMl.load();
            const auto rc = active && desc->type == FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION
                ? dispatchGraph(state.get(), &state->ml, desc) : call(*state, active, &Api::dispatch, desc);
            if (active && desc->type == FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION) {
                if (rc) state->rejected.store(true);
                else if (state->translatedReports.fetch_add(1) < 4) {
                    const auto& generated = *reinterpret_cast<const ffxDispatchDescFrameGeneration*>(desc);
                    fprintf(stderr, "FG_AUTO_GENERATE provider=4.0.2 frame=%llu generated=%u\n",
                        (unsigned long long)generated.frameID, generated.numGeneratedFrames);
                }
            }
            return rc;
        }
        std::lock_guard<std::mutex> lock(state->mutex);
        if (state->rejected.load() && !state->usingMl.load()) return original.dispatch(context, desc);
        if (!state->configured || !state->config.frameGenerationEnabled) {
            return call(*state, state->usingMl.load(), &Api::dispatch, desc);
        }
        auto input = fsrFgCamera::normalize(desc);
        auto& prepare = input.prepare;
        const bool compatible = input.status == fsrFgCamera::Status::camera && !prepare.header.pNext &&
            prepare.frameID == state->config.frameID && prepare.commandList && prepare.depth.resource &&
            prepare.motionVectors.resource && prepare.renderSize.width && prepare.renderSize.height &&
            prepare.renderSize.width <= state->options.maxRenderSize.width &&
            prepare.renderSize.height <= state->options.maxRenderSize.height &&
            std::isfinite(prepare.cameraNear) && std::isfinite(prepare.cameraFar) &&
            std::isfinite(prepare.cameraFovAngleVertical) && prepare.cameraFovAngleVertical > 0 &&
            prepare.cameraFovAngleVertical < 3.141593f && std::isfinite(prepare.viewSpaceToMetersFactor) &&
            prepare.viewSpaceToMetersFactor > 0;
        const bool rejected = state->rejected.load();
        if (!compatible || rejected) {
            const bool hadMl = state->usingMl.load();
            auto rc = switchProvider(*state, false);
            if (rc) return rc;
            if (hadMl) fprintf(stderr, "FG_AUTO provider=original reason=%s\n",
                rejected ? "provider_rejected" :
                input.status == fsrFgCamera::Status::camera ? "incompatible_frame" : input.reason);
            if (hadMl && desc->type == FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_V2) {
                auto fallback = *reinterpret_cast<const ffxDispatchDescFrameGenerationPrepareV2*>(desc);
                fallback.reset = true;
                return original.dispatch(context, &fallback.header);
            }
            return original.dispatch(context, desc);
        }
        if (!state->ml && !createMl(*state)) {
            state->rejected = true;
            fprintf(stderr, "FG_AUTO provider=original reason=ml_unavailable\n");
            return original.dispatch(context, desc);
        }
        if (!state->usingMl.load()) {
            bool restored = false;
            const auto rc = switchProvider(*state, true, &restored);
            if (rc) {
                state->rejected = true;
                if (!restored) return rc;
                fprintf(stderr, "FG_AUTO provider=original reason=ml_configuration\n");
                return original.dispatch(context, desc);
            }
            fprintf(stderr, "FG_AUTO provider=4.0.2 frame=%llu\n", (unsigned long long)prepare.frameID);
            prepare.reset = true;
        }
        const auto rc = dispatchGraph(state.get(), &state->ml, &prepare.header);
        if (rc) state->rejected = true;
        return rc;
    }

    ffxReturnCode_t queryGame(ffxContext* context, ffxQueryDescHeader* desc) {
        auto state = find(context);
        if (!state) return original.query(context, desc);
        return call(*state, state->usingMl.load(), &Api::query, desc);
    }

    ffxReturnCode_t destroyGame(ffxContext* context, const ffxAllocationCallbacks* allocator) {
        const auto key = context ? *context : nullptr;
        auto state = find(context);
        if (state) {
            std::lock_guard<std::mutex> lock(state->mutex);
            if (state->ml && state->usingMl.load()) {
                auto rc = drain(*state);
                if (rc) return rc;
                rc = disable(*state, true, true);
                if (rc) return rc;
                state->usingMl.store(false);
            }
            if (state->ml) {
                TranslationScope scope(translated.scope);
                const auto* mlAllocator = state->allocator ? &*state->allocator : nullptr;
                const auto rc = translated.destroy(&state->ml, mlAllocator);
                if (rc) return rc;
            }
            if (state->ownsGraph) {
                endGraph(state.get());
                state->ownsGraph = false;
            }
        }
        const auto rc = original.destroy(context, allocator);
        if (!rc && key) {
            std::lock_guard<std::mutex> lock(registry);
            contexts.erase(key);
            swapchains.erase(key);
        }
        return rc;
    }
};
