#pragma once
#include <cstdlib>
// The benchmark and the opt-in game build share the same single-flight worker.
namespace wfGame401::bench {
#ifdef WF_FG401_CUBE_TIMING
enum Mode : unsigned { Off, Standard, Exact };
inline std::atomic<unsigned> mode{Off};
inline std::atomic<ID3D12CommandQueue*> gameQueue{nullptr};
inline unsigned long long us(Clock::time_point t=Clock::now()){
    return std::chrono::duration_cast<std::chrono::microseconds>(t.time_since_epoch()).count();
}
inline bool useCompute(){
    char s[2]{};
    return GetEnvironmentVariableA("WF_CUBE_SDK_ASYNC",s,2)==1&&s[0]=='1';
}
inline unsigned snapshotAt(){
    static const unsigned first=[]{
        char s[8]{};
        const auto n=GetEnvironmentVariableA("WF_CUBE_SNAPSHOT_AT",s,sizeof(s));
        if(!n)return 0u;
        need(n<sizeof(s)&&std::strspn(s,"0123456789")==n,"invalid cube snapshot ID");
        return unsigned(std::strtoul(s,nullptr,10));
    }();
    return first;
}
inline bool feed(ID3D12CommandQueue* queue){
    char value[12]{};
    const auto len=GetEnvironmentVariableA("WF_CUBE_BLOCK",value,sizeof(value));
    need(len&&len<sizeof(value),"missing cube timing block");
    const unsigned selected=!strcmp(value,"off")?Off:!strcmp(value,"standard")?Standard:Exact;
    need(selected!=Exact||!strcmp(value,"exact"),"unknown cube timing block");
    gameQueue.store(queue);
    mode.store(selected);
    return selected!=Off;
}
inline void report(unsigned sequence,unsigned long long frame,ID3D12CommandQueue* q,UINT lists,
                   const TailTrial::Frame& f,Clock::time_point entered,Clock::time_point started,
                   Clock::time_point submitted,Clock::time_point drained,Clock::time_point finished){
    auto ms=[](auto a,auto b){return elapsed(a,b)*1000.;};
    log("SPLIT seq=%u id=%llu mode=%u tid=%lu same=%u type=%u lists=%u begin=%llu end=%llu "
        "prior=%.6f head=%.6f metal1=%.6f mid=%.6f metal2=%.6f tail=%.6f drain=%.6f fence=%.6f "
        "gpu1=%.6f gpu2=%.6f total=%.6f",
        sequence,frame,mode.load(),GetCurrentThreadId(),unsigned(q==gameQueue.load()),
        unsigned(q->GetDesc().Type),lists,us(entered),us(finished),
        ms(entered,started),f.headMs,f.stage[0].total,f.middleMs,f.stage[1].total,
        ms(f.boundary,submitted),ms(submitted,drained),ms(drained,finished),
        f.stage[0].gpu,f.stage[1].gpu,ms(entered,finished));
}
inline bool pipeline(){
    if(mode.load()!=Exact)return false;
    static const bool result=[]{
        char s[2]{};
        if(GetEnvironmentVariableA("WF_CUBE_PIPELINE",s,2)!=1||s[0]!='1')return false;
        wchar_t exe[4096]{};
        const auto n=GetModuleFileNameW(nullptr,exe,4096);
        const auto* name=n&&n<4096?std::wcsrchr(exe,L'\\'):nullptr;
        need(name&&!_wcsicmp(name+1,L"profile-cube.exe"),"test executable required");
        return true;
    }();
    return result;
}
#else
inline bool pipeline(){return asyncSelected();}
#endif
// Exactly one outstanding job. Post
// every dependency before returning to the AMD swapchain. In particular its
// interpolation completion signal MUST follow the physical tail on the queue.
class Worker {
#ifdef WF_FG401_QUEUE_STAMPS
    QueueStamps stamps;
#endif
#ifdef WF_FG402_HEAD_TRACE
    // Sample one in twelve submissions. The existing tail fence retires
    // all six GPU markers. No new CPU wait or queue dependency is added.
    bool measureHead=false;
    LONGLONG issueTick=0;
    static LONGLONG qpc(){
        LARGE_INTEGER t{};
        return QueryPerformanceCounter(&t)?t.QuadPart:0;
    }
#endif
    using Fence=Microsoft::WRL::ComPtr<ID3D12Fence>;
    Fence cpu,mid;
    // The D3D12 gate also gets signalled on failure to unblock the queue.
    // Only publish a successful Metal completion to the pacing policy.
    const std::shared_ptr<MetalProgress> completedMetal=std::make_shared<MetalProgress>();
    const bool firstStage=[]{
        char flag[12]{};
        const auto n=GetEnvironmentVariableA("METAL_FG_HANDOFF",flag,sizeof(flag));
#ifdef WF_FG402_CUBE
        if(n==10 && !std::strcmp(flag,"first-park"))return true;
#endif
        return n==5 && !std::strcmp(flag,"first");
    }();
    HANDLE begin=nullptr,finished=nullptr,event=nullptr;
    std::thread thread;
    std::atomic<bool> stop{false};
    std::atomic<bool> poisoned{false};
    std::mutex lifecycle;
    UINT64 epoch=0;
    bool serial=false;
    bool busy=false;
    TailTrial* owner=nullptr;
    uint64_t frame=0;
    Clock::time_point entered{},posted{};
    void fail(const char* why) noexcept {
        // A partially submitted frame must never be resubmitted. Unblock
        // any waits left on the queue, retain the split and reject more FG.
        poisoned.store(true,std::memory_order_release);
        const auto hr=cpu&&epoch ? cpu->Signal(epoch*2) : S_FALSE;
        log("ERROR async_worker=%s unblock=%08lx",why,static_cast<unsigned long>(hr));
    }
    void wait(ID3D12Fence* fence,UINT64 value,const char* why){
        if(fence->GetCompletedValue()==value)return;
        check(fence->SetEventOnCompletion(value,event),why);
        need(WaitForSingleObject(event,5000)==WAIT_OBJECT_0&&fence->GetCompletedValue()==value,why);
    }
    void process(){
        auto& t=*owner;
        auto& s=*t.split;
        auto& f=t.frames[t.current];
        const auto started=Clock::now();
#ifdef WF_FG402_HEAD_TRACE
        const auto waitStart=measureHead?qpc():0;
#endif
        wait(s.fence,1,"head event");
#ifdef WF_FG402_HEAD_TRACE
        const auto waitEnd=measureHead?qpc():0;
#endif
        f.headMs=elapsed(started,Clock::now())*1000;
        t.native(true);
        const auto middle=Clock::now();
        check(cpu->Signal(epoch*2-1),"early Metal complete");
        // This releases only CPU input pacing. The remaining Metal work,
        // the D3D12 tail and the SDK output fence stay ordered as before.
        if(firstStage)completedMetal->publish(epoch);
#ifdef WF_FG402_QUEUE_WAKE
        // Cube trial only. A long first fence can make the CPU wait for
        // graphics that are still running ahead of the first Metal group.
        if(f.headMs>=1.8 || MetalProgress::adaptive(epoch))
#else
        if(MetalProgress::adaptive(epoch))
#endif
            completedMetal->sample(epoch,std::chrono::duration_cast<std::chrono::microseconds>(
                middle-entered).count(),f.stage[0].gpu);
        wait(mid.Get(),epoch,"middle event");
        f.middleMs=elapsed(middle,Clock::now())*1000;
        t.native(false);
        InterlockedIncrement(&s.nativeCalls);
        f.boundary=Clock::now();
        check(cpu->Signal(epoch*2),"late Metal complete");
#ifdef WF_FG402_TAIL_PAIR
        const bool atTail=InputPacing::tailTrial(epoch);
        if(!atTail)completedMetal->publish(epoch);
#else
        if(!firstStage)completedMetal->publish(epoch);
#endif
#ifdef WF_FG401_CUBE_TIMING
        const auto signaled=Clock::now();
#endif
        wait(s.fence,2,"tail event");
#ifdef WF_FG402_TAIL_PAIR
        if(atTail)completedMetal->publish(epoch);
        if(epoch%16==8)log("TAIL_SIGNAL epoch=%llu fence=%u",epoch,unsigned(atTail));
#endif
        s.completion();
        const auto end=Clock::now();
        need(s.completed&&s.fence->GetCompletedValue()==2&&f.dispatched==182&&
             f.stage[0].gpu>0&&f.stage[1].gpu>0,"worker completion");
        f.wall=elapsed(entered,end)*1000;
#ifdef WF_FG402_HEAD_TRACE
        if(measureHead){
            stamps.report(t.sequence+1);
            LARGE_INTEGER hz{};
            QueryPerformanceFrequency(&hz);
            UINT64 gpu=0,cpuTick=0;
            const auto prior=qpc();
            const auto status=s.queue->GetClockCalibration(&gpu,&cpuTick);
            const auto post=qpc();
            log("HEAD_TIME seq=%u issue=%lld begin=%lld end=%lld hz=%lld hr=%08lx gpu=%llu cpu=%llu lo=%lld hi=%lld wait_ms=%.6f",
                t.sequence+1,issueTick,waitStart,waitEnd,hz.QuadPart,static_cast<unsigned long>(status),
                gpu,cpuTick,prior,post,f.headMs);
        }
#elif defined(WF_FG401_QUEUE_STAMPS)
        stamps.report(t.sequence+1);
#endif
#ifdef WF_FG401_CUBE_TIMING
        report(t.sequence+1,frame,s.queue,1,f,entered,started,signaled,signaled,end);
        log("WORKER seq=%u posted=%llu first=%llu second=%llu",t.sequence+1,us(posted),us(middle),us(signaled));
#else
        const auto seq=t.sequence+1;
        if(seq<=5||seq%60==0){
            log("ASYNC_DONE sequence=%u type=%u tid=%lu head_ms=%.4f middle_ms=%.4f tail_ms=%.4f",
                seq,unsigned(s.queue->GetDesc().Type),GetCurrentThreadId(),f.headMs,f.middleMs,elapsed(f.boundary,end)*1000);
            log("DONE sequence=%u frame=%llu metal=%u dx12=%u shared=1 gpu_ms=%.4f wall_ms=%.4f",
                seq,static_cast<unsigned long long>(frame),f.dispatched,f.trace.executed-5,f.native,f.wall);
        }
#endif
    }
    void run() noexcept {
        try {
            for(;;){
                need(WaitForSingleObject(begin,INFINITE)==WAIT_OBJECT_0,"worker wake");
                if(stop.load())return;
                process();
                need(SetEvent(finished),"worker finished");
            }
        }catch(const std::exception& e){fail(e.what());SetEvent(finished);}
        catch(...){fail("unexpected failure");SetEvent(finished);}
    }
    void initialize(TailTrial& t){
        check(t.device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(cpu.GetAddressOf())),"CPU gate");
        check(t.device->CreateFence(0,D3D12_FENCE_FLAG_NONE,IID_PPV_ARGS(mid.GetAddressOf())),"middle gate");
        try {
            begin=CreateEventW(nullptr,FALSE,FALSE,nullptr);
            finished=CreateEventW(nullptr,FALSE,FALSE,nullptr);
            event=CreateEventW(nullptr,FALSE,FALSE,nullptr);
            need(begin&&finished&&event,"worker events");
            thread=std::thread([this]{run();});
        }catch(...){
            closeEvents();
            throw;
        }
    }
    void closeEvents(){
        for(auto handle:{begin,finished,event})if(handle)CloseHandle(handle);
        begin=finished=event=nullptr;
    }
public:
    MetalHandoff handoff(uint64_t id){
        // The proxy drops its lock before polling. Retain the counter, never
        // a reference to a job that may be retired by the next Present.
        std::unique_lock<std::mutex> guard(lifecycle,std::try_to_lock);
        if(!guard || !busy || failed() || frame!=id || !cpu)return {};
        return {completedMetal,epoch,firstStage,
                std::chrono::duration_cast<std::chrono::microseconds>(entered.time_since_epoch()).count()};
    }
    bool failed()const{return poisoned.load(std::memory_order_acquire);}
    void reopen(){
        std::lock_guard<std::mutex> lock(lifecycle);
        need(!thread.joinable()&&!busy&&!failed(),"unfinished FG worker");
        // Keep epochs monotonic for outstanding pacing tickets.
        stop.store(false);
        serial=false;
        owner=nullptr;
    }
    bool post(TailTrial& t,ID3D12CommandQueue* q,UINT n,ID3D12CommandList*const* lists,uint64_t id){
        std::lock_guard<std::mutex> lock(lifecycle);
        auto& s=*t.split;
        need(!busy&&!failed()&&!stop.load()&&!s.submitted,"worker state");
        if(serial)return false;
        // A different SDK batch shape is handled by the original split
        // implementation, which preserves commands before and after the head.
        if(n!=1||lists[0]!=s.head||!t.middle||s.hudCapture||!t.mappedRead||
           t.mappedRead!=t.mappedWrite||!t.dual()){
            log("ASYNC_FALLBACK reason=batch lists=%u",n);
            return false;
        }
        if(!thread.joinable()){
            try{initialize(t);}catch(...){
                log("ASYNC_FALLBACK reason=initialize");
                serial=true;
                return false;
            }
        }
        owner=&t;frame=id;entered=Clock::now();
        auto execute=DllNativeSplit::queueOriginal;
#ifdef WF_FG402_HEAD_TRACE
        measureHead=(t.sequence+1)%12==0 && stamps.init(t.device,q);
        issueTick=measureHead?qpc():0;
        auto mark=[&](unsigned i){if(measureHead)stamps.mark(q,execute,i);};
#elif defined(WF_FG401_QUEUE_STAMPS)
        stamps.init(t.device,q);
        auto mark=[&](unsigned i){stamps.mark(q,execute,i);};
#else
        auto mark=[](unsigned){};
#endif
        ++epoch;
        s.queue=q;q->AddRef();s.submitted=true;
        *reinterpret_cast<void***>(s.head)=s.originalList;
        DllNativeSplit::current=nullptr;
        try {
            mark(0);
            execute(q,1,lists);
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
            if(s.privateHead){
                ID3D12CommandList* prefix[]={s.privateHead};
                execute(q,1,prefix);
            }
#endif
            mark(1);
            check(q->Signal(s.fence,1),"post head");
            check(q->Wait(cpu.Get(),epoch*2-1),"post early gate");
            ID3D12CommandList* part=t.middle.Get();
            mark(2);
            execute(q,1,&part);
            mark(3);
            check(q->Signal(mid.Get(),epoch),"post middle");
            check(q->Wait(cpu.Get(),epoch*2),"post late gate");
            part=s.tail;
            mark(4);
            execute(q,1,&part);
            mark(5);
            check(q->Signal(s.fence,2),"post tail");
            if(s.tailSubmitted)s.tailSubmitted(q,s.head,s.tail);
            posted=Clock::now();
            need(SetEvent(begin),"worker start");
            busy=true;
        }catch(...){fail("incomplete post");}
        return true;
    }
private:
    void retire(Triplet& triplet,bool signaled=false){
        if(!busy)return;
#ifdef WF_FG401_CUBE_TIMING
        const auto start=Clock::now();
#endif
        if(!signaled && WaitForSingleObject(finished,15000)!=WAIT_OBJECT_0){
            poisoned.store(true);
            log("ERROR async_worker=retire_timeout");
            throw std::runtime_error("worker timeout");
        }
        busy=false;
        if(failed())return;
        auto& t=*owner;
        triplet.complete(frame);
        t.split.reset();t.middle.Reset();t.allocator.Reset();
        ++t.sequence;
#ifdef WF_FG401_CUBE_TIMING
        log("REAP seq=%u wait_ms=%.6f",t.sequence,elapsed(start,Clock::now())*1000);
#endif
    }
public:
    // The application can still be submitting commands. Never wait here
    // for a previous frame which may depend on the submission thread.
    bool tryReap(Triplet& triplet){
        std::unique_lock<std::mutex> lock(lifecycle,std::try_to_lock);
        if(!lock || failed() || serial || stop.load())return false;
        if(!busy)return true;
        if(WaitForSingleObject(finished,0)!=WAIT_OBJECT_0)return false;
        retire(triplet,true);
        return !failed();
    }
    void reap(Triplet& triplet){
        std::lock_guard<std::mutex> lock(lifecycle);
        retire(triplet);
    }
    void close(Triplet& triplet){
        std::lock_guard<std::mutex> lock(lifecycle);
        if(!thread.joinable())return;
        retire(triplet);
        stop.store(true);
        need(SetEvent(begin),"shutdown event");
        thread.join();
        closeEvents();
        if(!failed()){cpu.Reset();mid.Reset();}
    }
};
}
