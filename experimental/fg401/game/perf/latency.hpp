// Cube only. Measure until DXGI acknowledges both outputs of each input.
// In the verified 2x path the second output is the real frame.
// The poller never touches input devices or makes calls into the FG worker.
struct CubeLatency {
    struct Row {
        long long begin=0, returned=0, released=0, firstQuery=0, queries=0, sleeps=0;
        unsigned before=0,after=0,budget=0;
    };
    std::vector<Row> rows;
    std::vector<long long> seen;
    std::vector<long long> queryTime,pollGap;
    std::atomic<bool> stop{false},bad{false};
    std::chrono::steady_clock::time_point epoch=std::chrono::steady_clock::now();
    IDXGISwapChain3* swap;
    unsigned limit,budgetUs;
    bool adaptive=false;
    long long avgUs=0;
    const bool precise=GetEnvironmentVariableA("WF_CUBE_PRECISE",nullptr,0)>0;
    // Benchmark instrumentation only. Avoid Sleep(1) rounding to a 33 ms
    // scheduler tick. Yield to runnable threads, don't change process priority.
    void pauseUntil(long long us) const {
        if(!precise){Sleep(1);return;}
        while(now()<us)SwitchToThread();
    }
    std::thread poller;
    long long now() const {
        return std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now()-epoch).count();
    }
    CubeLatency(IDXGISwapChain3* chain,unsigned n,unsigned cap,unsigned us)
        :rows(n),seen(2*n),queryTime(2*n),pollGap(2*n),swap(chain),limit(cap),budgetUs(us),poller([this]{
        unsigned prev=0;
        auto prior=now();
        do {
            unsigned count=0;
            auto begin=now();
            if(swap->GetLastPresentCount(&count)!=S_OK || count<prev || count>seen.size()){
                bad=true;return;
            }
            auto t=now();
            while(prev<count){
                queryTime[prev]=t-begin;
                pollGap[prev]=begin-prior;
                seen[prev++]=t;
            }
            prior=t;
            if(prev==seen.size())return;
            pauseUntil(t+500);
        } while(!stop);
    }){
        char flag[2]{};
        printf("CUBE_POLL precise=%u\n",unsigned(precise));
        adaptive=GetEnvironmentVariableA("WF_CUBE_LATE_INPUT",flag,2)==1&&flag[0]=='1';
        if(adaptive)limit=2;
    }
    void start(unsigned i){rows.at(i).begin=now();}
    void end(unsigned i,unsigned nextLimit=~0u){
        Row& r=rows.at(i);
        r.returned=now();
        if(swap->GetLastPresentCount(&r.before)!=S_OK)throw std::runtime_error("latency query");
        r.firstQuery=now()-r.returned;
        r.after=r.before;
        r.budget=limit?budgetUs:0;
        if(adaptive){
            // Budget from the previous Present cadence only. A long pause or
            // a new profile invalidates the estimate. Never poll for a fixed
            // number of outputs after an error or wait for a queue drain.
            const auto dt=i?r.returned-rows[i-1].returned:0;
            if(!i || i%(rows.size()/5)==0 || dt<=0 || dt>=80000)avgUs=0;
            else avgUs=avgUs?(3*avgUs+dt)/4:dt;
            r.budget=avgUs<26000?0:unsigned(std::min(5000LL,avgUs-25000));
        }
        const auto deadline=r.returned+std::min(nextLimit,r.budget);
        while(limit && r.after+limit<2*(i+1) && now()<deadline){
            const auto prior=now();
            pauseUntil(std::min(prior+500,deadline));
            const auto query=now();
            r.sleeps+=query-prior;
            if(swap->GetLastPresentCount(&r.after)!=S_OK)throw std::runtime_error("latency query");
            r.queries+=now()-query;
        }
        r.released=now();
    }
    void finish(const std::wstring& base){
        // The scene has already drained the last pair.
        Sleep(12);
        stop=true;poller.join();
        if(bad||!seen.back())throw std::runtime_error("incomplete latency samples");
        auto* f=_wfopen((base+L"\\latency.csv").c_str(),L"wbx");
        if(!f)throw std::runtime_error("latency file");
        fprintf(f,"i,cap,start,returned,released,before,after,first,second,budget\n");
        for(unsigned i=0;i<rows.size();++i){
            const auto& r=rows[i];
            fprintf(f,"%u,%u,%lld,%lld,%lld,%u,%u,%lld,%lld,%u\n",i,limit,r.begin,r.returned,
                    r.released,r.before,r.after,seen[i*2],seen[i*2+1],r.budget);
        }
        if(fclose(f))throw std::runtime_error("latency output");
        f=_wfopen((base+L"\\queries.csv").c_str(),L"wbx");
        if(!f)throw std::runtime_error("timing file");
        fprintf(f,"i,initial,recheck,sleep,q1,gap1,q2,gap2\n");
        for(unsigned i=0;i<rows.size();++i){
            auto &r=rows[i];
            fprintf(f,"%u,%lld,%lld,%lld,%lld,%lld,%lld,%lld\n",i,r.firstQuery,r.queries,r.sleeps,
                queryTime[i*2],pollGap[i*2],queryTime[i*2+1],pollGap[i*2+1]);
        }
        if(fclose(f))throw std::runtime_error("timing close");
    }
    ~CubeLatency(){stop=true;if(poller.joinable())poller.join();}
};
