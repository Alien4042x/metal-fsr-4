#pragma once
#include "input_pacing.hpp"

namespace wfGame401 {
inline bool inputPacingSelected(){
    char flag[2]{};
    return GetEnvironmentVariableA("METAL_FG401_LATENCY",flag,2)==1 && flag[0]=='1';
}
inline InputPacing::Tick inputUs(){
    return std::chrono::duration_cast<std::chrono::microseconds>(Clock::now().time_since_epoch()).count();
}
inline void waitForInput(IDXGISwapChain4* chain,InputPacing::Plan plan,unsigned id) {
    if(plan.limit==plan.start)return;
    unsigned first=0,count=0;
    for(unsigned poll=0;;++poll){
        if(chain->GetLastPresentCount(&count)!=S_OK || count>plan.expected){
            if(id%60==0)log("INPUT_PACE skip=query id=%u",id);
            return;
        }
        if(!poll)first=count;
        auto now=inputUs();
        if(!plan.wait(count,now)){
            if(id<=5||id%60==0)
                log("INPUT_PACE id=%u before=%u after=%u wait_us=%lld budget_us=%lld",id,
                    plan.expected-first,plan.expected-count,static_cast<long long>(now-plan.start),
                    static_cast<long long>(plan.releaseTwo-plan.start));
            return;
        }
        const auto until=std::min<InputPacing::Tick>(plan.limit,now+200);
        do{SwitchToThread();}while(inputUs()<until);
    }
}
}
