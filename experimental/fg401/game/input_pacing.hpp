#pragma once
#include <cstdint>

namespace wfGame401 {
// Limit CPU lead at the return from Present. The engine, not this DLL,
// owns input sampling and the point at which the HUD lists are submitted.
struct InputPacing {
#ifdef WF_FG402_TAIL_PAIR
    // Hidden Cube only. Each 96-input load contains both policies. Swap
    // the order every two loads so neither policy always runs second.
    static constexpr bool tailTrial(std::uint64_t job){
#ifdef WF_FG402_TAIL_FIXED
        return job!=0;
#else
        return job && ((job-1)/48%2 != (job-1)/192%2);
#endif
    }
#endif
    using Tick = std::int64_t;
    enum class Mode { Off, Fraction, Two, Cadence, Overlap };
    struct Plan {
        unsigned expected;
        Tick start;
        Tick releaseTwo;
        Tick limit;

        bool wait(unsigned count, Tick now, bool metalDone=false) const {
            if (count >= expected || now < start || now >= limit) return false;
            const auto lead = expected - count;
            return lead > 2 || (lead == 2 && !metalDone && now < releaseTwo);
        }
    };
    struct Adaptive {
        Tick ready=0, first=0, gpu=0, target=0, finished=0;
        // A single atomic word binds the Metal measurement and completion
        // offset to this worker job. Ignore unrepresentable or stale samples.
        static std::uint64_t pack(std::uint64_t epoch,Tick elapsed,double gpuMs){
            if(!epoch || epoch>UINT32_MAX || elapsed<=0 || elapsed>65535 ||
               !(gpuMs>=0.001 && gpuMs<=65.535))return 0;
            return (epoch<<32)|(std::uint64_t(elapsed)<<16)|std::uint64_t(gpuMs*1000+.5);
        }
        void observe(Plan p,Tick now,unsigned count,std::uint64_t epoch,Tick entered,std::uint64_t sample){
            if(target || now<p.start || count>p.expected || p.expected-count>2)return;
            if(!ready)ready=now;
            if(!epoch || sample>>32!=epoch || entered<=0 || entered>p.start)return;
            const Tick duration=sample&65535, offset=(sample>>16)&65535;
            if(!duration || !offset || offset>now-entered)return;
            first=entered+offset;
            gpu=duration;
            // Avoid sampling input at the instant a backed-up queue drains
            // to two outputs. Allow overlap only if that transition was
            // early enough.
            target=first+gpu*4/5;
            if(target<ready+gpu*3/2)target=ready+gpu*3/2;
            if(target>p.releaseTwo)target=p.releaseTwo;
        }
        bool release(Tick now,bool done){
            // With a late previous present, sampling immediately at the
            // final signal increases input age. Give the queue a small
            // recovery interval, never more than 800 us or past the plan.
            if(done && !finished)finished=now;
            if(!target)return done;
            if(finished){
                const Tick until=finished+(gpu<6400?gpu/8:800);
                if(target>until)target=until;
            }
            return now>=target;
        }
    };
    unsigned submitted=0, generated=0;
    Tick last=0, period=0;
    void cut() { last=period=0; }

    Plan submit(Tick now, unsigned totalGenerated, bool success, bool active, Mode mode=Mode::Fraction) {
        if (success) ++submitted;
        const bool pair=success && active && mode!=Mode::Off && totalGenerated==generated+1;
        generated=totalGenerated;
        const Tick dt=now-last;
        const bool paced=pair && last>0 && dt>=10000 && dt<=70000;
        last=pair?now:0;
        if(mode==Mode::Cadence || mode==Mode::Overlap) {
            // Estimate one pair interval before waiting. Discard the estimate
            // at a cut, missing callback or a discontinuity in presentation.
            period=paced?(period?(period*3+dt)/4:dt):0;
            const Tick cap=period<40000?period/2:20000;
            // End the wait at the Metal -> D3D12 handoff, before the tail
            // fence. A slow worker must not hold up the next frame forever.
            if(mode==Mode::Overlap){
                const Tick until=period<40000?period*42/100:16800;
                return {submitted+generated,now,now+until,now+cap};
            }
            const Tick delay=period<50000?period*32/100:16000;
            return {submitted+generated,now,now+delay,now+cap};
        }
        // Waiting for the entire preceding pair can starve the next render.
        // Keep a small budget for excess lead even when frame time spikes.
        if(mode==Mode::Two) {
            const Tick cap=paced?(dt<35000?dt/7:5000):0;
            return {submitted+generated,now,now,now+cap};
        }
        // A failed or late query must never block a game frame indefinitely.
        return {submitted+generated,now,now+(paced?dt*39/100:0),now+(paced?16000:0)};
    }
};
}
