#pragma once
// WineForge-Internal: fsr4/hud-command-trace-v1.

#include "../bridge/hud_texture_dump.hpp"
#include <algorithm>
#include <atomic>
#include <cstdarg>
#include <mutex>

namespace wfHudTrace {
using List = ID3D12GraphicsCommandList;
static constexpr unsigned frameLimit = 2, eventLimit = 4096;
static std::mutex mutex;
static std::atomic<bool> active{false}, installed{false};
static bool done = false, runtimeEnabled = false;
static std::atomic<ID3D12CommandQueue*> runtimeQueue{nullptr};
static thread_local struct {
    const void* head = nullptr;
    const void* tail = nullptr;
} pendingContinuation;
static bool tailQueued = false;
static UINT64 runtimeSerial = 0;
static ID3D12Resource* prepareDepth = nullptr;
static ID3D12Resource* prepareMotion = nullptr;
static wchar_t trigger[MAX_PATH]{}, path[MAX_PATH]{}, edgePrefix[MAX_PATH]{};
static FILE* log = nullptr;
static const void* swap = nullptr;
static ID3D12CommandQueue* queue = nullptr;
static UINT width = 0, height = 0;
static unsigned frame = 0, event = 0, dropped = 0, nextRecording = 0;
static std::array<SIZE_T, 16> backbufferRtvs{};
static Microsoft::WRL::ComPtr<ID3D12Resource> edgeTarget;
static const void* fsrHead = nullptr;
static const void* fsrTail = nullptr;
static bool edgeAttempted = false, edgeSupported = true;
static thread_local bool edgeCopyRecording = false;
struct EdgePlan {
    Microsoft::WRL::ComPtr<ID3D12Resource> target;
    D3D12_RESOURCE_STATES before{}, after{};
    unsigned frame = 0, recording = 0;
    const void* owner = nullptr;
    bool runtime = false;
    UINT64 serial = 0;
#ifdef WF_FG402_INLINE_EARLY
    bool preparedInline = false;
#endif
};

static bool observing() {
    return active.load(std::memory_order_relaxed) || runtimeQueue.load(std::memory_order_relaxed);
}

static unsigned afterHead = 0;
static D3D12_RESOURCE_STATES submittedState{};
static bool submittedStateKnown = false;
static std::recursive_mutex submissionMutex;

struct Recording {
    const void* list = nullptr;
    unsigned id = 0;
    SIZE_T rtv = 0;
    D3D12_VIEWPORT viewport{};
    D3D12_RECT scissor{};
    D3D12_RESOURCE_STATES first{}, last{};
    bool stateKnown = false, unsafe = false;
    unsigned draws = 0;
    bool fullscreenTriangle = false, geometryBarrier = false;

    void use(D3D12_RESOURCE_STATES before, D3D12_RESOURCE_STATES after) {
        if (stateKnown) unsafe |= last != before;
        else first = before;
        stateKnown = true;
        last = after;
    }
};
static std::array<Recording, 512> recordings{};

// Only called under mutex. Record CPU encoding order and queue submits separately.
static void record(const char* type, const char* format, ...) {
    if (!log) return;
    if (event == eventLimit) { ++dropped; return; }
    std::fprintf(log,"HUD_COMMAND event=%s seq=%u frame=%u ",type,++event,frame);
    va_list args;
    va_start(args,format);
    std::vfprintf(log,format,args);
    va_end(args);
    std::fputc('\n',log);
}

static Recording* find(const void* list) {
    for (auto& entry : recordings) {
        if (entry.list == list) return &entry;
        if (!entry.list) { entry = Recording{list,++nextRecording}; return &entry; }
    }
    ++dropped;
    return nullptr;
}
static unsigned recordingId(const void* list) {
    auto* entry = find(list);
    return entry ? entry->id : 0;
}

#ifdef WF_FG402_INLINE_EARLY
// A pre-UI copy may already be part of the upscale continuation or the
// next HUD list. Track one recording, without retaining its command list.
static struct InlineCapture {
    const void* list = nullptr;
    unsigned id = 0, draws = 0;
    UINT64 serial = 0;
#ifdef WF_FG402_SPLIT_PRESENT
    const void* finalList = nullptr;
    bool follow = false;
#endif
    bool matches(const Recording* entry, D3D12_RESOURCE_STATES end=D3D12_RESOURCE_STATE_PRESENT) const {
        return list && serial==runtimeSerial && entry && entry->list==list && entry->id==id &&
               entry->draws>draws && entry->stateKnown && !entry->unsafe &&
               entry->last==end;
    }
} inlineCapture;

static void noteInline(const void* owner,List* list,ID3D12Resource* target) {
    std::lock_guard<std::mutex> lock(mutex);
    if(!runtimeEnabled || owner!=swap || target!=edgeTarget.Get() || edgeAttempted)return;
    if(auto* entry=find(list))inlineCapture={list,entry->id,entry->draws,runtimeSerial};
}
#endif

using Reset = HRESULT (STDMETHODCALLTYPE*)(List*, ID3D12CommandAllocator*, ID3D12PipelineState*);
using ClearState = void (STDMETHODCALLTYPE*)(List*, ID3D12PipelineState*);
using Draw = void (STDMETHODCALLTYPE*)(List*, UINT, UINT, UINT, UINT);
using DrawIndexed = void (STDMETHODCALLTYPE*)(List*, UINT, UINT, UINT, INT, UINT);
using Viewports = void (STDMETHODCALLTYPE*)(List*, UINT, const D3D12_VIEWPORT*);
using Scissors = void (STDMETHODCALLTYPE*)(List*, UINT, const D3D12_RECT*);
using Barrier = void (STDMETHODCALLTYPE*)(List*, UINT, const D3D12_RESOURCE_BARRIER*);
using EnhancedBarrier = void (STDMETHODCALLTYPE*)(ID3D12GraphicsCommandList7*, UINT, const D3D12_BARRIER_GROUP*);
using Targets = void (STDMETHODCALLTYPE*)(List*, UINT, const D3D12_CPU_DESCRIPTOR_HANDLE*, WINBOOL, const D3D12_CPU_DESCRIPTOR_HANDLE*);
static Reset originalReset;
static ClearState originalClearState;
static Draw originalDraw;
static DrawIndexed originalDrawIndexed;
static Viewports originalViewports;
static Scissors originalScissors;
static Barrier originalBarrier;
static EnhancedBarrier originalEnhancedBarrier;
static Targets originalTargets;

static void clearRecording(List* list, bool newRecording) {
#ifdef WF_FG401_GAME
    wfCamera401::clear(list,newRecording);
#endif
    if (!observing()) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (newRecording && !afterHead && list == fsrHead && list == fsrTail)
        edgeAttempted = true; // Reset discarded the observed original dispatch.
    if (log || edgeTarget) if (auto* entry = find(list)) {
        if (newRecording) *entry = Recording{list,++nextRecording};
        else {
            entry->rtv = 0;
            entry->viewport = {};
            entry->scissor = {};
        }
    }
}

static HRESULT STDMETHODCALLTYPE reset(List* list, ID3D12CommandAllocator* allocator, ID3D12PipelineState* state) {
    const auto hr = originalReset(list,allocator,state);
    if (SUCCEEDED(hr)) clearRecording(list,true);
    return hr;
}

static void STDMETHODCALLTYPE clearState(List* list, ID3D12PipelineState* state) {
    clearRecording(list,false);
    originalClearState(list,state);
}

static void STDMETHODCALLTYPE viewports(List* list, UINT count, const D3D12_VIEWPORT* viewport) {
#ifdef WF_FG401_GAME
    wfCamera401::viewports(list,count,viewport);
#endif
    if (observing()) {
        std::lock_guard<std::mutex> lock(mutex);
        if (log || edgeTarget) if (auto* entry = find(list))
            entry->viewport = count == 1 && viewport ? *viewport : D3D12_VIEWPORT{};
    }
    originalViewports(list,count,viewport);
}

static void STDMETHODCALLTYPE scissors(List* list, UINT count, const D3D12_RECT* rect) {
    if (observing()) {
        std::lock_guard<std::mutex> lock(mutex);
        if (log || edgeTarget) if (auto* entry = find(list)) entry->scissor = count == 1 && rect ? *rect : D3D12_RECT{};
    }
    originalScissors(list,count,rect);
}

static void STDMETHODCALLTYPE targets(List* list, UINT count, const D3D12_CPU_DESCRIPTOR_HANDLE* rtv,
                                      WINBOOL range, const D3D12_CPU_DESCRIPTOR_HANDLE* dsv) {
#ifdef WF_FG401_GAME
    wfCamera401::targets(list,count,rtv,range,dsv);
#endif
    if (observing()) {
        std::lock_guard<std::mutex> lock(mutex);
        if (log || edgeTarget) if (auto* entry = find(list)) entry->rtv = count == 1 && rtv ? rtv->ptr : 0;
    }
    originalTargets(list,count,rtv,range,dsv);
}

static void noteDraw(List* list, UINT count, UINT instances, unsigned indexed) {
#ifdef WF_FG401_GAME
    if(count&&instances)wfCamera401::draw(list);
#endif
    if (!observing()) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (!log && !edgeTarget) return;
    auto* entry = find(list);
    if (!entry || !entry->rtv ||
        std::find(backbufferRtvs.begin(),backbufferRtvs.end(),entry->rtv) == backbufferRtvs.end()) return;
    if (edgeTarget) {
        ++entry->draws;
        entry->use(D3D12_RESOURCE_STATE_RENDER_TARGET,D3D12_RESOURCE_STATE_RENDER_TARGET);
    }
    const auto& v = entry->viewport;
    const auto& s = entry->scissor;
    const bool full = v.TopLeftX == 0 && v.TopLeftY == 0 && v.Width == float(width) && v.Height == float(height) &&
                      s.left <= 0 && s.top <= 0 && s.right >= LONG(width) && s.bottom >= LONG(height);
    if (edgeTarget) entry->fullscreenTriangle |= full && count == 3 && instances == 1 && !indexed;
    record("backbuffer_draw","list=%p recording=%u rtv=%llu count=%u indexed=%u full=%u",
           static_cast<void*>(list),entry->id,static_cast<unsigned long long>(entry->rtv),count,indexed,unsigned(full));
}

static void STDMETHODCALLTYPE draw(List* list, UINT vertices, UINT instances, UINT vertex, UINT instance) {
    noteDraw(list,vertices,instances,0);
    originalDraw(list,vertices,instances,vertex,instance);
}

static void STDMETHODCALLTYPE drawIndexed(List* list, UINT indices, UINT instances, UINT index, INT vertex, UINT instance) {
    noteDraw(list,indices,instances,1);
    originalDrawIndexed(list,indices,instances,index,vertex,instance);
}

static void STDMETHODCALLTYPE barrier(List* list, UINT count, const D3D12_RESOURCE_BARRIER* barriers) {
    if (observing() && barriers && !edgeCopyRecording) {
        constexpr unsigned shaderRead = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE |
                                        D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE;
        for (UINT i = 0; i < count; ++i) {
            const auto& b = barriers[i];
            if ((runtimeEnabled || edgePrefix[0]) && (b.Type == D3D12_RESOURCE_BARRIER_TYPE_TRANSITION ||
                                  b.Type == D3D12_RESOURCE_BARRIER_TYPE_ALIASING)) {
                std::lock_guard<std::mutex> lock(mutex);
                if (edgeTarget) {
                    if (b.Type == D3D12_RESOURCE_BARRIER_TYPE_ALIASING &&
                        (!b.Aliasing.pResourceBefore || !b.Aliasing.pResourceAfter ||
                         b.Aliasing.pResourceBefore == edgeTarget.Get() || b.Aliasing.pResourceAfter == edgeTarget.Get())) {
                        if (auto* entry = find(list)) entry->unsafe = true;
                    }
                    if (b.Type == D3D12_RESOURCE_BARRIER_TYPE_TRANSITION && list == fsrTail &&
                        (b.Transition.pResource == prepareDepth || b.Transition.pResource == prepareMotion)) {
                        if (auto* entry = find(list)) entry->geometryBarrier = true;
                    }
                    if (b.Type == D3D12_RESOURCE_BARRIER_TYPE_TRANSITION && b.Transition.pResource == edgeTarget.Get()) {
                        if (auto* entry = find(list)) {
                            const auto& t = b.Transition;
                            entry->unsafe |= b.Flags != D3D12_RESOURCE_BARRIER_FLAG_NONE ||
                                             (t.Subresource != 0 && t.Subresource != D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES);
                            entry->use(t.StateBefore,t.StateAfter);
                            record("backbuffer_transition","list=%p recording=%u before=%u after=%u flags=%u",
                                   static_cast<void*>(list),entry->id,unsigned(t.StateBefore),unsigned(t.StateAfter),
                                   unsigned(b.Flags));
                        }
                    }
                }
            }
            if (!active.load(std::memory_order_relaxed) || b.Type != D3D12_RESOURCE_BARRIER_TYPE_TRANSITION) continue;
            const auto& t = b.Transition;
            if (!t.pResource || t.StateBefore != D3D12_RESOURCE_STATE_RENDER_TARGET ||
                !(t.StateAfter & shaderRead) || !isNamedHudTexture(t.pResource)) continue;
            std::lock_guard<std::mutex> lock(mutex);
            if (log) record("hud_to_shader","list=%p recording=%u resource=%p flags=%u subresource=%u",
                            static_cast<void*>(list),recordingId(list),static_cast<void*>(t.pResource),
                            unsigned(b.Flags),t.Subresource);
        }
    }
    originalBarrier(list,count,barriers);
}

static void STDMETHODCALLTYPE enhancedBarrier(ID3D12GraphicsCommandList7* list, UINT count,
                                              const D3D12_BARRIER_GROUP* groups) {
    if (observing()) {
        std::lock_guard<std::mutex> lock(mutex);
        if (edgeTarget) for (UINT i = 0; i < count; ++i) {
            if (groups[i].Type != D3D12_BARRIER_TYPE_TEXTURE) continue;
            for (UINT j = 0; j < groups[i].NumBarriers; ++j) {
                const auto* resource = groups[i].pTextureBarriers[j].pResource;
                if (resource != edgeTarget.Get() &&
                    (list != fsrTail || (resource != prepareDepth && resource != prepareMotion))) continue;
                if (auto* entry = find(static_cast<List*>(list))) entry->unsafe = true;
            }
        }
    }
    originalEnhancedBarrier(list, count, groups);
}

#ifdef WF_FG_DIAGNOSTIC_CAPTURE
static bool pathOption(const wchar_t* name, wchar_t (&value)[MAX_PATH]) {
    const auto length = GetEnvironmentVariableW(name,value,MAX_PATH);
    return length >= 4 && length < MAX_PATH && value[1] == L':' && value[2] == L'\\';
}
#endif

static void install(ID3D12Device* device) {
    std::lock_guard<std::mutex> lock(mutex);
    if (installed.load(std::memory_order_relaxed)) return;
    char option[2]{};
    runtimeEnabled = GetEnvironmentVariableA("METAL_FG_HUD_QUEUE_BOUNDARY",option,2) == 1 && option[0] == '1';
#ifdef WF_FG_DIAGNOSTIC_CAPTURE
    if (!pathOption(L"METAL_FG_HUD_TRACE_TRIGGER",trigger) || !pathOption(L"METAL_FG_HUD_TRACE_PATH",path))
        trigger[0] = 0;
    if (!trigger[0] || !pathOption(L"METAL_FG_HUD_EDGE_CAPTURE_PREFIX",edgePrefix) ||
        std::wcslen(edgePrefix) >= MAX_PATH - 12) edgePrefix[0] = 0;
#endif
    // A one-shot image dump and live frame generation are separate run modes.
    if (edgePrefix[0]) runtimeEnabled = false;
    if (!runtimeEnabled && !trigger[0]) return;
    Microsoft::WRL::ComPtr<ID3D12CommandAllocator> allocator;
    Microsoft::WRL::ComPtr<List> list;
    HMODULE self = nullptr;
    if (FAILED(device->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT,IID_PPV_ARGS(&allocator))) ||
        FAILED(device->CreateCommandList(0,D3D12_COMMAND_LIST_TYPE_DIRECT,allocator.Get(),nullptr,IID_PPV_ARGS(&list))) ||
        FAILED(list->Close()) ||
        !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN|GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                            reinterpret_cast<LPCWSTR>(&install),&self)) {
        std::fputs("HUD_COMMAND_TRACE unavailable=direct_list\n",stderr);
        return;
    }
    void** table = *reinterpret_cast<void***>(list.Get());
    // ID3D12GraphicsCommandList slots for the opt-in frame boundary observer.
    constexpr size_t slots = 47;
    DWORD protection = 0;
    if (!VirtualProtect(table, slots*sizeof(void*), PAGE_READWRITE, &protection)) {
        std::fputs("HUD_COMMAND_TRACE unavailable=vtable_access\n",stderr);
        return;
    }
    originalReset = reinterpret_cast<Reset>(table[10]);
    originalClearState = reinterpret_cast<ClearState>(table[11]);
    originalDraw = reinterpret_cast<Draw>(table[12]);
    originalDrawIndexed = reinterpret_cast<DrawIndexed>(table[13]);
    originalViewports = reinterpret_cast<Viewports>(table[21]);
    originalScissors = reinterpret_cast<Scissors>(table[22]);
    originalBarrier = reinterpret_cast<Barrier>(table[26]);
    originalTargets = reinterpret_cast<Targets>(table[46]);
    InterlockedExchangePointer(table+10,reinterpret_cast<void*>(&reset));
    InterlockedExchangePointer(table+11,reinterpret_cast<void*>(&clearState));
    InterlockedExchangePointer(table+12,reinterpret_cast<void*>(&draw));
    InterlockedExchangePointer(table+13,reinterpret_cast<void*>(&drawIndexed));
    InterlockedExchangePointer(table+21,reinterpret_cast<void*>(&viewports));
    InterlockedExchangePointer(table+22,reinterpret_cast<void*>(&scissors));
    InterlockedExchangePointer(table+26,reinterpret_cast<void*>(&barrier));
    InterlockedExchangePointer(table+46,reinterpret_cast<void*>(&targets));
    DWORD unused = 0;
    if (!VirtualProtect(table, slots*sizeof(void*), protection, &unused))
        std::fputs("HUD_COMMAND_TRACE protection_restore_failed\n",stderr);
    if (runtimeEnabled || edgePrefix[0]) {
        Microsoft::WRL::ComPtr<ID3D12GraphicsCommandList7> enhanced;
        const auto hr = list.As(&enhanced);
        edgeSupported = hr == E_NOINTERFACE;
        if (SUCCEEDED(hr)) {
            auto** enhancedTable = *reinterpret_cast<void***>(enhanced.Get());
            auto** slot = enhancedTable + 80; // ID3D12GraphicsCommandList7::Barrier
            edgeSupported = static_cast<List*>(enhanced.Get()) == list.Get() &&
                            VirtualProtect(slot,sizeof(*slot),PAGE_READWRITE,&protection);
            if (edgeSupported) {
                originalEnhancedBarrier = reinterpret_cast<EnhancedBarrier>(*slot);
                InterlockedExchangePointer(slot,reinterpret_cast<void*>(&enhancedBarrier));
                if (!VirtualProtect(slot,sizeof(*slot),protection,&unused))
                    std::fputs("HUD_COMMAND_TRACE enhanced_protection_restore_failed\n",stderr);
            }
        }
    }
    installed.store(true,std::memory_order_release);
}

static void handoff(const void* owner, ID3D12CommandQueue* commandQueue, void* list, ID3D12Resource* target,
                    UINT w, UINT h, const SIZE_T* handles, size_t count,
                    ID3D12Resource* depth, ID3D12Resource* motion, bool gameUpscale) {
    std::lock_guard<std::mutex> lock(mutex);
    if (!installed.load(std::memory_order_relaxed) || (!runtimeEnabled && done) ||
        ((log || edgeTarget) && swap != owner)) return;
    swap = owner; queue = commandQueue; width = w; height = h;
    backbufferRtvs.fill(0);
    std::copy_n(handles,std::min(count,backbufferRtvs.size()),backbufferRtvs.begin());
    // The game upscaler keeps recording on the same list. Only its explicit
    // successful dispatch may enter this route. A missing split is not proof.
    const bool single = gameUpscale && runtimeEnabled && list && !pendingContinuation.head;
    if ((runtimeEnabled || (log && edgePrefix[0])) && edgeSupported && !edgeAttempted &&
        !fsrHead && target && count &&
        (single || (!gameUpscale && pendingContinuation.head == list))) {
        if (runtimeEnabled && (!log || single)) recordings.fill({});
        fsrHead = list;
        fsrTail = single ? list : pendingContinuation.tail;
        edgeTarget = target;
        if (runtimeEnabled) {
            ++runtimeSerial;
            prepareDepth = depth;
            prepareMotion = motion;
            runtimeQueue.store(commandQueue,std::memory_order_release);
        }
    }
    pendingContinuation = {};
    if (log) record("fsr_handoff","list=%p recording=%u output=%ux%u targets=%zu",list,recordingId(list),w,h,count);
}

static EdgePlan submit(ID3D12CommandQueue* submittedOn, UINT count, ID3D12CommandList* const* lists) {
    if (!observing()) return {};
    std::lock_guard<std::mutex> lock(mutex);
    if (submittedOn != queue || (!log && !edgeTarget)) return {};
    EdgePlan plan;
    if (log) for (UINT i=0;i<count;++i)
        record("submit","list=%p recording=%u index=%u total=%u",
               static_cast<void*>(lists[i]),recordingId(lists[i]),i,count);
    if (!edgeTarget || edgeAttempted || !count) return {};
#ifdef WF_FG402_SPLIT_PRESENT
    // A copy in the continuation can precede both the HUD and a separate
    // PRESENT barrier. Never issue another copy or register on a partial chain.
    if(inlineCapture.follow){
        const auto* entry=count==1 ? find(lists[0]) : nullptr;
        edgeAttempted=true;
        if(!tailQueued || !inlineCapture.matches(find(fsrTail),D3D12_RESOURCE_STATE_RENDER_TARGET) ||
           !entry || entry->unsafe || !entry->stateKnown || entry->list==fsrHead || entry->list==fsrTail ||
           entry->first!=D3D12_RESOURCE_STATE_RENDER_TARGET)return {};
        if(afterHead==1 && entry->draws && entry->last==D3D12_RESOURCE_STATE_RENDER_TARGET){
            edgeAttempted=false;
            ++afterHead;
            return {};
        }
        if(((afterHead==1 && entry->draws) || (afterHead==2 && !entry->draws)) &&
           entry->last==D3D12_RESOURCE_STATE_PRESENT){
            inlineCapture.finalList=entry->list;
            return {edgeTarget,entry->first,entry->last,frame,entry->id,swap,true,runtimeSerial,true};
        }
        return {};
    }
#endif
    if (afterHead == 1) {
        ++afterHead;
        const auto* entry = count == 1 ? find(lists[0]) : nullptr;
        if (entry && lists[0] != fsrHead && lists[0] != fsrTail && entry->draws && submittedStateKnown &&
            entry->stateKnown && !entry->unsafe && submittedState == entry->first &&
            (!runtimeEnabled || tailQueued)) {
            plan = {edgeTarget,submittedState,entry->last,frame,entry->id,swap,runtimeEnabled,runtimeSerial};
#ifdef WF_FG402_INLINE_EARLY
            plan.preparedInline=runtimeEnabled && inlineCapture.matches(entry);
#endif
            edgeAttempted = true;
            record("edge_candidate","list=%p recording=%u before=%u after=%u draws=%u format=%u width=%llu height=%u",
                   static_cast<void*>(lists[0]),entry->id,unsigned(plan.before),unsigned(plan.after),entry->draws,
                   unsigned(edgeTarget->GetDesc().Format),static_cast<unsigned long long>(edgeTarget->GetDesc().Width),
                   edgeTarget->GetDesc().Height);
        } else {
            record("edge_rejected","reason=candidate_or_state submits=%u recording=%u draws=%u queued_valid=%u queued=%u first=%u last=%u unsafe=%u tail_queued=%u",
                   count,entry?entry->id:0,entry?entry->draws:0,unsigned(submittedStateKnown),unsigned(submittedState),
                   entry?unsigned(entry->first):0,entry?unsigned(entry->last):0,entry?unsigned(entry->unsafe):0,unsigned(tailQueued));
        }
    } else if (!afterHead) {
        for (UINT i=0;i<count;++i) {
            if (lists[i] != fsrHead) continue;
            const auto* tail = fsrTail ? find(fsrTail) : nullptr;
            afterHead = 1;
            // A single, unsplit list includes its own tail. The queue lock
            // serializes this submit through downstream execution, so the
            // next HUD submission cannot be processed before that tail.
            if (runtimeEnabled && fsrHead == fsrTail && count == 1) tailQueued = true;
#ifdef WF_FG402_INLINE_EARLY
            // A split has one logical head. The continuation is submitted
            // by the upscaler inside downstream(), never as a second hook.
            if(runtimeEnabled && count==1 && inlineCapture.matches(tail)){
                edgeAttempted=true;
                return {edgeTarget,tail->first,tail->last,frame,tail->id,swap,true,runtimeSerial,true};
            }
#ifdef WF_FG402_SPLIT_PRESENT
            if(runtimeEnabled && count==1 && inlineCapture.matches(tail,D3D12_RESOURCE_STATE_RENDER_TARGET)){
                inlineCapture.follow=true;
                return {};
            }
#endif
#endif
            submittedStateKnown = count == 1 && tail && tail->draws && tail->stateKnown && !tail->unsafe;
            if (runtimeEnabled && submittedStateKnown)
                submittedStateKnown = tail->draws == 1 && tail->fullscreenTriangle && !tail->geometryBarrier &&
                                      tail->last == D3D12_RESOURCE_STATE_RENDER_TARGET;
            if (submittedStateKnown) submittedState = tail->last;
            record("edge_head","recording=%u tail=%u state_valid=%u state=%u tail_draws=%u full_triangle=%u geometry_barrier=%u",
                   recordingId(lists[i]),tail?tail->id:0,unsigned(submittedStateKnown),unsigned(submittedState),
                   tail?tail->draws:0,tail?unsigned(tail->fullscreenTriangle):0,tail?unsigned(tail->geometryBarrier):0);
            break;
        }
    }
    return plan;
}

static bool needsSubmissionOrder(ID3D12CommandQueue* submittedOn) {
    return runtimeQueue.load(std::memory_order_acquire) == submittedOn ||
           (active.load(std::memory_order_acquire) && edgePrefix[0]);
}

static bool current(const EdgePlan& plan) {
    std::lock_guard<std::mutex> lock(mutex);
#ifdef WF_FG402_INLINE_EARLY
    if(plan.preparedInline){
        if(!tailQueued)return false;
#ifdef WF_FG402_SPLIT_PRESENT
        if(inlineCapture.follow){
            const auto* last=inlineCapture.finalList ? find(inlineCapture.finalList) : nullptr;
            if(!last || last->id!=plan.recording || last->unsafe || !last->stateKnown ||
               last->last!=D3D12_RESOURCE_STATE_PRESENT ||
               !inlineCapture.matches(find(fsrTail),D3D12_RESOURCE_STATE_RENDER_TARGET))return false;
        }else
#endif
        if(inlineCapture.id!=plan.recording || !inlineCapture.matches(find(inlineCapture.list)))return false;
    }
#endif
    return swap == plan.owner && edgeTarget.Get() == plan.target.Get() && runtimeSerial == plan.serial;
}

static void edgeResult(const EdgePlan& plan, const char* reason) {
    std::lock_guard<std::mutex> lock(mutex);
    if (log) {
        record("edge_result","source_frame=%u recording=%u status=%s",plan.frame,plan.recording,reason);
        std::fflush(log);
    }
}

static void continuation(List* head, List* tail) {
    pendingContinuation = {head,tail};
    if (!active.load(std::memory_order_relaxed)) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (log) {
        record("fsr_continuation","head=%p head_recording=%u tail=%p tail_recording=%u",
               static_cast<void*>(head),recordingId(head),static_cast<void*>(tail),recordingId(tail));
    }
}

static void submittedTail(ID3D12CommandQueue* submittedOn, List* head, List* tail) {
    if (runtimeQueue.load(std::memory_order_acquire) != submittedOn) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (submittedOn == queue && head == fsrHead && tail == fsrTail && afterHead == 1) tailQueued = true;
}

static void clearEdge() {
#ifdef WF_FG402_INLINE_EARLY
    inlineCapture={};
#endif
    runtimeQueue.store(nullptr,std::memory_order_release);
    edgeTarget.Reset();
    tailQueued = false;
    prepareDepth = prepareMotion = nullptr;
    if (runtimeEnabled) edgeAttempted = false;
    fsrHead = fsrTail = nullptr;
    afterHead = 0;
    submittedStateKnown = false;
    for (auto& entry : recordings) {
        entry.stateKnown = entry.unsafe = false;
        entry.draws = 0;
        entry.fullscreenTriangle = entry.geometryBarrier = false;
    }
}

static void endRuntimeFrame(const void* owner) {
    if (!runtimeQueue.load(std::memory_order_acquire)) return;
    std::lock_guard<std::mutex> lock(mutex);
    if (swap == owner) clearEdge();
}

#ifdef WF_FG_DIAGNOSTIC_CAPTURE
static bool edgeActive() {
    return active.load(std::memory_order_acquire) && edgePrefix[0];
}

static void invalidate(const void* owner) {
    std::lock_guard<std::mutex> lock(mutex);
    if (swap == owner && edgeTarget) {
        clearEdge();
        record("edge_rejected","reason=swapchain_reset");
    }
}

static void present(const void* owner, bool missing, bool captured, HRESULT status, unsigned generated, unsigned failures) {
    std::lock_guard<std::mutex> lock(mutex);
    if (!installed.load(std::memory_order_relaxed) || !trigger[0] || done || swap != owner) return;
    if (!log) {
        const auto attributes = GetFileAttributesW(trigger);
        if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_DIRECTORY)) return;
        log = _wfopen(path,L"wbx");
        if (!log) { done = true; std::fputs("HUD_COMMAND_TRACE unavailable=output\n",stderr); return; }
        std::fprintf(log,"HUD_COMMAND_TRACE_BEGIN frames=%u max_events=%u\n",frameLimit,eventLimit);
        if (edgePrefix[0] && !edgeSupported) record("edge_rejected","reason=enhanced_barrier_observation_unavailable");
        active.store(true,std::memory_order_release);
        return;
    }
    record("present","missing=%u captured=%u hr=%08lx generated_total=%u callback_failures=%u",
           unsigned(missing),unsigned(captured),static_cast<unsigned long>(status),generated,failures);
    if (edgePrefix[0]) clearEdge();
    if (++frame == frameLimit) {
        std::fprintf(log,"HUD_COMMAND_TRACE_END frames=%u events=%u dropped=%u\n",frame,event,dropped);
        active.store(false,std::memory_order_release);
        std::fclose(log);
        log = nullptr; done = true;
    }else std::fflush(log);
}
#endif
}
