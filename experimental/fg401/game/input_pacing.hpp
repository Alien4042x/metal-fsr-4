#pragma once
#include <cstdint>

namespace wfGame401 {
// Limit CPU lead at the return from Present. The engine, not this DLL,
// owns input sampling and the point at which the HUD lists are submitted.
struct InputPacing {
    using Tick = std::int64_t;
    struct Plan {
        unsigned expected;
        Tick start;
        Tick releaseTwo;
        Tick limit;

        bool wait(unsigned count, Tick now) const {
            if (count >= expected || now < start || now >= limit) return false;
            const auto lead = expected - count;
            return lead > 2 || (lead == 2 && now < releaseTwo);
        }
    };
    unsigned submitted=0, generated=0;
    Tick last=0;
    void cut() { last=0; }

    Plan submit(Tick now, unsigned totalGenerated, bool success, bool active) {
        if (success) ++submitted;
        const bool pair=success && active && totalGenerated==generated+1;
        generated=totalGenerated;
        const Tick dt=now-last;
        const bool paced=pair && last>0 && dt>=10000 && dt<=70000;
        last=pair?now:0;
        // A failed or late query must never block a game frame indefinitely.
        return {submitted+generated,now,now+(paced?dt*39/100:0),now+(paced?16000:0)};
    }
};
}
