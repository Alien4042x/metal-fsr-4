#pragma once
// DXGI owns a single ExecuteCommandLists hook. The upscaler and AMD FG
// use separate continuations, with pre-UI capture ordered at submission.
#include "../bridge/fg_queue_mode.hpp"
#ifdef WF_FG401_GAME
#include "../../experimental/fg401/game/dispatch.hpp"
#ifdef WF_FG401_ASYNC
#include "../../experimental/fg401/game/early.hpp"
#endif
#include "../../experimental/fg401/game/camera_probe.hpp"
#endif
#include "hud_command_trace.hpp"
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
namespace wfNativeGraph {
    bool submit(ID3D12CommandQueue*, UINT, ID3D12CommandList*const*) noexcept;
}
#endif
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
#include "hud_edge_capture.hpp"
#endif

namespace wfFgQueue {
#ifdef WF_FG401_GAME
using Execute = DllNativeSplit::Execute;
inline Execute& queueOriginal = DllNativeSplit::queueOriginal;
#else
using Execute = void(STDMETHODCALLTYPE*)(ID3D12CommandQueue*,UINT,ID3D12CommandList*const*);
static Execute queueOriginal = nullptr;
#endif
static constexpr unsigned executeSlot = 10;
static std::mutex installMutex;
static void** observedTable = nullptr;
static std::atomic<Execute> upscaleObserver{nullptr};
static const char* captureQueueBoundary(ID3D12CommandQueue*,const wfHudTrace::EdgePlan&,bool afterHud=false);

static void STDMETHODCALLTYPE downstreamExecute(ID3D12CommandQueue* queue,UINT count,ID3D12CommandList*const* lists){
#if defined(WF_FG401_ASYNC) || defined(WF_FG401_CUBE_TIMING)
    // The exclusive FG401 owner already claimed its one SDK list above
    // the upscaler observer. Do not consult the DXGI split of another
    // queue while forwarding unrelated game or upscaler submissions.
    if(wfGame401::live.load(std::memory_order_acquire)
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
       || metalFgShaderCache::nativeReady.load(std::memory_order_acquire)
#endif
    ){
        queueOriginal(queue,count,lists);
        return;
    }
#endif
#ifdef WF_FG401_GAME
    DllNativeSplit::execute(queue,count,lists);
#else
    queueOriginal(queue,count,lists);
#endif
}

static void STDMETHODCALLTYPE execute(ID3D12CommandQueue* queue, UINT count, ID3D12CommandList* const* lists) noexcept {
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    if (wfNativeGraph::submit(queue,count,lists)) return;
#endif
#ifdef WF_FG401_GAME
    if (wfGame401::submit(queue,count,lists)) return;
#endif
    auto upscale = upscaleObserver.load(std::memory_order_acquire);
    auto downstream = upscale ? upscale : &downstreamExecute;
    std::unique_lock<std::recursive_mutex> serial(wfHudTrace::submissionMutex,std::defer_lock);
    if (wfHudTrace::needsSubmissionOrder(queue)) serial.lock();
#ifdef WF_FG401_GAME
    wfCamera401::submitted(queue,count,lists);
#endif
    const auto plan = wfHudTrace::submit(queue,count,lists);
#if defined(WF_FG401_HUD_TIMING) || defined(WF_FG401_ASYNC)
    bool markHud=false;
#endif
#ifdef WF_FG402_INLINE_EARLY
    if(plan.preparedInline){
        // The copy and PrepareV2 were already recorded. Never issue them
        // again. Registration must follow the actual HUD submission.
        markHud=true;
    }else
#endif
    if (plan.runtime) {
        wfHudTrace::edgeCopyRecording = true;
        const char* result = captureQueueBoundary(queue,plan);
        wfHudTrace::edgeCopyRecording = false;
        wfHudTrace::edgeResult(plan,result);
#ifdef WF_FG401_HUD_TIMING
        markHud=!std::strcmp(result,"prepared_amd") && (plan.serial<=4 || plan.serial%15==0);
#endif
#ifdef WF_FG401_ASYNC
        if (wfGame401::earlySelected() && plan.after==D3D12_RESOURCE_STATE_PRESENT &&
            !std::strcmp(result,"prepared_amd")) markHud=true;
#endif
    }
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
    if (plan.target && !plan.runtime) {
        std::unique_ptr<wfHudTrace::EdgeReadback> capture(new (std::nothrow) wfHudTrace::EdgeReadback);
        const char* status = "readback_allocation_failed";
        if (capture) {
            wfHudTrace::edgeCopyRecording = true;
            status = capture->prepare(queue,plan);
            wfHudTrace::edgeCopyRecording = false;
        }
        if (!status) {
            auto* before = capture->list(0);
            auto* after = capture->list(1);
            queueOriginal(queue,1,&before);
            downstream(queue,count,lists);
            queueOriginal(queue,1,&after);
            if (capture->finish(queue)) {
                status = capture->savePair(wfHudTrace::edgePrefix) ? "saved_pair" : "write_failed";
            } else {
                status = "fence_wait_failed";
                // The queue may still own the copies, so keep their references until process exit.
                capture.release();
            }
        } else downstream(queue,count,lists);
        wfHudTrace::edgeResult(plan,status);
        return;
    }
#endif
    downstream(queue,count,lists);
#if defined(WF_FG401_HUD_TIMING) || defined(WF_FG401_ASYNC)
    // Only the SDK may execute a registered FG list at the real Present.
    if(markHud){
        const char* status=captureQueueBoundary(queue,plan,true);
#ifdef WF_FG401_HUD_TIMING
        if(std::strcmp(status,"marked"))wfGame401::log("HUD_MARK_SKIP reason=%s",status);
#else
        (void)status;
#endif
    }
#endif
}

static bool pin(Execute entry) {
    HMODULE module = nullptr;
    return GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                              reinterpret_cast<LPCWSTR>(entry), &module) != 0;
}

// Called with installMutex held. A split can outlive either FFX context.
// Keep the dispatcher and its downstream code loaded for the process lifetime.
static bool install(ID3D12CommandQueue* queue) {
    auto** table = *reinterpret_cast<void***>(queue);
    auto* entry = reinterpret_cast<void*>(&execute);
    if (observedTable) return observedTable == table && table[executeSlot] == entry;
    if (queueOriginal || !pin(&execute)) return false;
    DWORD protection = 0;
    auto** slot = table + executeSlot;
    if (!VirtualProtect(slot, sizeof(*slot), PAGE_READWRITE, &protection)) return false;
    queueOriginal = reinterpret_cast<Execute>(*slot);
    InterlockedExchangePointer(slot, entry);
    observedTable = table;
    DWORD unused = 0;
    if (!VirtualProtect(slot, sizeof(*slot), protection, &unused))
        std::fputs("FG_QUEUE_OBSERVER protection_restore_failed\n", stderr);
    std::fputs("FG_QUEUE_OBSERVER owner=dxgi mode=amd\n", stderr);
    return true;
}

static bool ensure(ID3D12CommandQueue* queue) {
    std::lock_guard<std::mutex> lock(installMutex);
    return install(queue);
}

static bool bindUpscale(ID3D12CommandQueue* queue, Execute upscale, Execute* downstream) {
    if (!queue || !upscale || !downstream) return false;
    std::lock_guard<std::mutex> lock(installMutex);
    const auto bound = upscaleObserver.load(std::memory_order_relaxed);
    if (!install(queue)) return false;
    if (bound) return bound == upscale && *downstream == &downstreamExecute;
    if (!pin(upscale)) return false;
    *downstream = &downstreamExecute;
    upscaleObserver.store(upscale, std::memory_order_release);
    std::fputs("FG_QUEUE_OBSERVER bound=metal_fsr4\n", stderr);
    return true;
}
}
