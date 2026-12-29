#pragma once
#include <atomic>
#include <cstring>
#include <memory>
#include "input_pacing.hpp"

namespace wfGame401 {
inline InputPacing::Mode inputPacingSelected(){
    char flag[2]{};
    using Mode=InputPacing::Mode;
    if(GetEnvironmentVariableA("METAL_FG401_LATENCY",flag,2)!=1)return Mode::Off;
    if(flag[0]=='4')return Mode::Overlap;
    if(flag[0]=='3')return Mode::Cadence;
    return flag[0]=='2'?Mode::Two:flag[0]=='1'?Mode::Fraction:Mode::Off;
}
inline InputPacing::Tick inputUs(){
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now().time_since_epoch()).count();
}
struct MetalProgress {
    std::atomic<UINT64> epoch{0};
    std::atomic<UINT64> firstSample{0};
    static bool adaptive(UINT64 job){
        static const auto selected=[]{
            char flag[12]{};
            auto n=GetEnvironmentVariableA("METAL_FG_HANDOFF",flag,sizeof(flag));
#ifdef WF_FG402_CUBE
            if(n==6 && !std::strcmp(flag,"paired"))return 2;
#endif
            return n==8 && !std::strcmp(flag,"adaptive")?1:0;
        }();
#ifdef WF_FG402_CUBE
        // Test only. Reverse order after each pair of 96-input loads.
        // Job zero selects the event transport for the entire process.
        if(selected==2 && job)return ((job-1)/48%2)!=((job-1)/192%2);
#else
        (void)job;
#endif
        return selected!=0;
    }
    // Keep the wakeup alive across a concurrent swapchain reset. Only the
    // epoch grants an early release. Stale wakeups just cause a fresh poll.
    static char mode(unsigned id){
        static const char selected=[]{
            char flag[12]{};
            const auto n=GetEnvironmentVariableA("METAL_FG_HANDOFF",flag,sizeof(flag));
            if(adaptive(0) || (n==4 && !std::strcmp(flag,"park")))return 'B';
#ifdef WF_FG402_CUBE
            if(n==10 && !std::strcmp(flag,"first-park"))return 'B';
            if(n==4 && !std::strcmp(flag,"near"))return 'C';
            if(n==5 && !std::strcmp(flag,"cycle"))return 'X';
#endif
            return 'A';
        }();
#ifdef WF_FG402_CUBE
        if(selected=='X' && id){
            // Cube rotates all six orders for both 96-frame workloads.
            const unsigned i=id-1;
            const char* order[]={"ABC","BCA","CAB","CBA","ACB","BAC"};
            return order[(i/192)%6][(i/32)%3];
        }
#else
        (void)id;
#endif
        return selected;
    }
    HANDLE wake=mode(0)=='A'?nullptr:CreateEventW(nullptr,FALSE,FALSE,nullptr);
    ~MetalProgress(){if(wake)CloseHandle(wake);}
    void sample(UINT64 value,InputPacing::Tick elapsed,double gpuMs){
        const auto data=InputPacing::Adaptive::pack(value,elapsed,gpuMs);
        if(!data)return;
        firstSample.store(data,std::memory_order_release);
        if(wake)SetEvent(wake);
    }
    void publish(UINT64 value){
        epoch.store(value,std::memory_order_release);
        if(wake && mode(unsigned(value))!='A')SetEvent(wake);
    }
};
struct MetalHandoff {
    std::shared_ptr<const MetalProgress> completed;
    UINT64 value=0;
    bool firstStage=false;
    InputPacing::Tick entered=0;
#ifdef WF_FG402_REFERENCE
    Microsoft::WRL::ComPtr<ID3D12Fence> gpuFence{};
#endif
};
inline void waitForInput(IDXGISwapChain4* chain,InputPacing::Plan plan,unsigned id,const MetalHandoff& handoff) {
    if(plan.limit==plan.start)return;
#ifdef WF_FG402_TAIL_PAIR
    // A delayed job may use the remaining budget, never extend the cap.
    const bool tail=InputPacing::tailTrial(handoff.value);
    if(tail)plan.releaseTwo=plan.limit;
#endif
    unsigned first=0,count=0;
    const auto policy=handoff.completed?MetalProgress::mode(id):'A';
#ifdef WF_FG402_CUBE
    if(policy=='C')plan.releaseTwo=plan.start+(plan.releaseTwo-plan.start)*32/42;
#endif
    auto event=policy!='A'?handoff.completed->wake:nullptr;
    const bool adaptive=handoff.completed && MetalProgress::adaptive(handoff.value);
    InputPacing::Adaptive stage;
    [[maybe_unused]] InputPacing::Tick parked=0;
    for(unsigned poll=0;;++poll){
        if(chain->GetLastPresentCount(&count)!=S_OK || count>plan.expected){
            if(id%60==0)log("INPUT_PACE skip=query id=%u",id);
            return;
        }
        if(!poll)first=count;
        auto now=inputUs();
        bool done=handoff.completed && handoff.completed->epoch.load(std::memory_order_acquire)>=handoff.value;
#ifdef WF_FG402_REFERENCE
        if(handoff.gpuFence){
            const auto completed=handoff.gpuFence->GetCompletedValue();
            need(completed!=UINT64_MAX,"reference GPU input fence");
            done=completed>=handoff.value;
        }
#endif
        if(adaptive && !stage.target)
            stage.observe(plan,now,count,handoff.value,handoff.entered,
                          handoff.completed->firstSample.load(std::memory_order_acquire));
        const auto release=adaptive?stage.release(now,done):done;
#ifdef WF_FG402_QUEUE_WAKE
        // This advances only the two-output pacing deadline. The worker
        // still signals its epoch after the last GPU fence. The first
        // sample is tagged so an earlier job cannot open the next gate.
        const bool backlog=plan.expected-first>2;
        if(tail && !adaptive && handoff.completed && !stage.target && !done &&
           (WF_FG402_QUEUE_WAKE==1 || !backlog)){
            stage.observe(plan,now,count,handoff.value,handoff.entered,
                          handoff.completed->firstSample.load(std::memory_order_acquire));
            if(stage.target){
                stage.target=std::min(plan.releaseTwo,stage.first+3400);
                plan.releaseTwo=stage.target;
            }
        }
#endif
        const bool waiting=plan.wait(count,now);
        const auto deadline=stage.target?stage.target:plan.releaseTwo;
        if(!plan.wait(count,now,release)){
#ifdef WF_FG402_QUEUE_WAKE
            if(id%16==8)log("QUEUE_WAKE id=%u first=%lld budget=%lld",id,
                (long long)(stage.target?stage.first-plan.start:0),(long long)(plan.releaseTwo-plan.start));
#if WF_FG402_QUEUE_WAKE == 2
            // Sample consecutive jobs to expose alternating queue depth.
            if(id%16==8 || id%16==9)log("QUEUE_GUARD id=%u epoch=%llu prior=%u left=%u early=%u",id,
                handoff.value,plan.expected-first,plan.expected-count,
                unsigned(stage.target && !done && plan.expected-count==2 && now<plan.limit));
#endif
#endif
#ifdef WF_FG402_TAIL_PAIR
            if(id%16==8)log("TAIL_GATE id=%u epoch=%llu fence=%u done=%u left=%u us=%lld cap=%lld",
                id,handoff.value,unsigned(tail),unsigned(done),plan.expected-count,
                (long long)(now-plan.start),(long long)(plan.limit-plan.start));
#endif
            if(id<=5||id%60==0)
                log("INPUT_PACE id=%u before=%u after=%u wait_us=%lld budget_us=%lld cap_us=%lld",id,
                    plan.expected-first,plan.expected-count,static_cast<long long>(now-plan.start),
                    static_cast<long long>(plan.releaseTwo-plan.start),static_cast<long long>(plan.limit-plan.start));
            if(handoff.value && (id<=5||id%60==0))
                log("INPUT_HANDOFF id=%u value=%llu released=%u",id,handoff.value,unsigned(waiting));
            if(handoff.firstStage && (id<=5||id%60==0))
                log("INPUT_STAGE id=%u signal=first completed=%u",id,unsigned(done));
#ifdef WF_FG402_CUBE
            if(adaptive && id%16==8)
                log("INPUT_ADAPT id=%u epoch=%llu gpu_us=%lld first_us=%lld ready_us=%lld finish_us=%lld target_us=%lld wait_us=%lld budget_us=%lld left=%u late=%u",
                    id,handoff.value,(long long)stage.gpu,(long long)(stage.target?stage.first-plan.start:0),
                    (long long)(stage.ready?stage.ready-plan.start:-1),
                    (long long)(stage.finished?stage.finished-plan.start:-1),
                    (long long)(stage.target?stage.target-plan.start:0),(long long)(now-plan.start),
                    (long long)(plan.releaseTwo-plan.start),plan.expected-count,unsigned(done));
            if(MetalProgress::mode(0)!='A' && id%32==16)
                log("INPUT_PARK id=%u policy=%c blocked_us=%lld wait_us=%lld",id,policy,
                    static_cast<long long>(parked),static_cast<long long>(now-plan.start));
#endif
            return;
        }
        // A short interruptible sleep leaves the end of the deadline to
        // the normal poller. Recheck both the counter and epoch on wake.
        if(event && !done && deadline-now>=2200){
            const auto ms=std::min<InputPacing::Tick>(adaptive && !stage.ready?1:3,(deadline-now-1200)/1000);
            if(WaitForSingleObject(event,DWORD(ms))==WAIT_FAILED)event=nullptr;
            parked+=inputUs()-now;
            continue;
        }
        if(handoff.firstStage && !done && plan.releaseTwo-now>2000){
            Sleep(1);
            continue;
        }
        const auto until=std::min<InputPacing::Tick>(adaptive && deadline>now?deadline:plan.limit,now+200);
        do{SwitchToThread();}while(inputUs()<until);
    }
}
}
