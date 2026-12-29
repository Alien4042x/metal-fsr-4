#include "input_pacing.hpp"
#include <cassert>
int main() {
#ifdef WF_FG402_TAIL_PAIR
    using Timing=wfGame401::InputPacing;
    assert(!Timing::tailTrial(0));
    for(unsigned input=0;input<768;++input){
#ifdef WF_FG402_TAIL_FIXED
        assert(Timing::tailTrial(input+1));
#else
        assert(Timing::tailTrial(input+1)==("ABABBABA"[input/48%8]=='B'));
#endif
    }
    const Timing::Plan fence{12,1000,17000,17000};
    assert(fence.wait(10,16999) && !fence.wait(10,16999,true));
    assert(fence.wait(9,16999,true) && !fence.wait(9,17000));
    assert(!fence.wait(11,1000));
#endif
    using Stage=wfGame401::InputPacing::Adaptive;
    const wfGame401::InputPacing::Plan plan{4,40000,54000,56500};
    Stage adaptive;
    auto sample=Stage::pack(2,7000,5.25);
    assert(!Stage::pack(0,7000,5) && !Stage::pack(1,65536,5) &&
           !Stage::pack(1,1,-1) && !Stage::pack(1,42,66) && !Stage::pack(1ULL<<32,1,1));
    adaptive.observe(plan,40500,2,1,39000,sample);
    adaptive.observe(plan,45999,2,2,39000,sample);
    assert(!adaptive.target);
    adaptive.observe(plan,46200,2,2,39000,sample);
    assert(adaptive.gpu==5250 && adaptive.first==46000 && adaptive.target==50200);
    adaptive.observe(plan,47000,2,2,39000,Stage::pack(2,7300,7));
    assert(adaptive.target==50200);
    Stage queued;
    queued.observe(plan,41000,1,2,39000,sample);
    assert(!queued.ready && !queued.target);
    queued.observe(plan,44800,2,2,39000,0);
    queued.observe(plan,46200,2,2,39000,sample);
    assert(queued.ready==44800 && queued.target==52675);
    Stage longJob;
    longJob.observe(plan,53000,2,3,39900,Stage::pack(3,12000,11));
    assert(longJob.target==plan.releaseTwo);
    assert(!longJob.release(53000,true) && longJob.target==53800);
    assert(!longJob.release(53799,true) && longJob.release(53800,true));
    assert(!queued.release(52000,true) && queued.target==52656);
    assert(queued.release(52656,true));
    assert(!adaptive.release(50199,false) && adaptive.release(50200,false));
    Stage missing;
    assert(missing.release(43210,true));
    assert(plan.wait(1,adaptive.target,true) && !plan.wait(2,adaptive.target,true));
    assert(!plan.wait(3,plan.start,false) && !plan.wait(1,plan.limit,false));
    wfGame401::InputPacing p;
    auto first=p.submit(1000,1,true,true);
    assert(!first.wait(0,1000));
    auto next=p.submit(33000,2,true,true);
    assert(next.expected==4 && next.releaseTwo==45480);
    assert(next.wait(1,45480) && !next.wait(1,49000));
    assert(next.wait(2,45479) && !next.wait(2,45480));
    assert(!next.wait(3,33000) && !next.wait(5,33000));
    assert(!p.submit(65000,2,true,false).wait(0,65000));
    assert(!p.submit(97000,3,true,true).wait(0,97000));
    assert(!p.submit(200000,4,true,true).wait(0,200000));
    p.cut();
    assert(!p.submit(232000,5,true,true).wait(0,232000));
    assert(!p.submit(264000,5,false,true).wait(0,264000));
    auto resumed=p.submit(296000,6,true,true);
    assert(resumed.expected==13 && !resumed.wait(0,296000));
    assert(!p.submit(328000,8,true,true).wait(0,328000));

    using Mode=wfGame401::InputPacing::Mode;
    wfGame401::InputPacing gate;
    auto warm=gate.submit(1000,1,true,true,Mode::Two);
    assert(warm.limit==warm.start);
    auto pair=gate.submit(33000,2,true,true,Mode::Two);
    assert(pair.limit==37571 && pair.wait(1,33000));
    assert(!pair.wait(2,33000) && !pair.wait(1,37571));
    assert(!pair.wait(1,32999) && !pair.wait(5,33000));
    auto slow=gate.submit(83000,3,true,true,Mode::Two);
    assert(slow.limit==88000);
    gate.cut();
    assert(!gate.submit(115000,4,true,true,Mode::Two).wait(0,115000));
    assert(!gate.submit(147000,4,true,true,Mode::Two).wait(0,147000));
    assert(!gate.submit(179000,5,true,true,Mode::Two).wait(0,179000));
    assert(!gate.submit(184000,6,true,true,Mode::Two).wait(0,184000));
    assert(!gate.submit(256000,7,true,true,Mode::Two).wait(0,256000));
    assert(!gate.submit(288000,8,true,true,Mode::Off).wait(0,288000));
    assert(!gate.submit(320000,9,true,true,Mode::Two).wait(0,320000));
    assert(!gate.submit(352000,10,true,false,Mode::Two).wait(0,352000));

    wfGame401::InputPacing cadence;
    assert(!cadence.submit(1000,1,true,true,Mode::Cadence).wait(0,1000));
    auto c=cadence.submit(33000,2,true,true,Mode::Cadence);
    assert(c.releaseTwo==43240 && c.limit==49000);
    assert(c.wait(2,43239) && !c.wait(2,43240) && !c.wait(3,33000));
    assert(c.wait(1,48999) && !c.wait(1,49000));
    c=cadence.submit(73000,3,true,true,Mode::Cadence);
    assert(c.releaseTwo==83880 && c.limit==90000);
    cadence.cut();
    assert(!cadence.submit(105000,4,true,true,Mode::Cadence).wait(0,105000));
    c=cadence.submit(165000,5,true,true,Mode::Cadence);
    assert(c.releaseTwo==181000 && c.limit==185000);
    assert(!cadence.submit(197000,5,true,true,Mode::Cadence).wait(0,197000));
    assert(!cadence.submit(229000,6,true,true,Mode::Cadence).wait(0,229000));
    assert(!cadence.submit(320000,7,true,true,Mode::Cadence).wait(0,320000));

    wfGame401::InputPacing overlap;
    assert(!overlap.submit(1000,1,true,true,Mode::Overlap).wait(0,1000));
    auto o=overlap.submit(33000,2,true,true,Mode::Overlap);
    assert(o.expected==4 && o.limit==49000 && o.releaseTwo==46440);
    assert(o.wait(1,33000,true) && o.wait(2,33000) && !o.wait(3,33000));
    assert(!o.wait(2,34000,true) && !o.wait(2,46440));
    assert(!o.wait(1,49000) && !o.wait(1,32999) && !o.wait(5,33000));
    o=overlap.submit(97000,3,true,true,Mode::Overlap);
    assert(o.limit==117000 && o.releaseTwo==113800 && o.wait(3,116999,true) && !o.wait(4,97000,true));
    overlap.cut();
    assert(!overlap.submit(129000,4,true,true,Mode::Overlap).wait(0,129000));
    assert(!overlap.submit(161000,4,true,true,Mode::Overlap).wait(0,161000));
    assert(!overlap.submit(193000,5,true,true,Mode::Overlap).wait(0,193000));
    assert(!overlap.submit(225000,6,true,false,Mode::Overlap).wait(0,225000));
    assert(!overlap.submit(257000,7,false,true,Mode::Overlap).wait(0,257000));
    assert(!overlap.submit(289000,8,true,true,Mode::Overlap).wait(0,289000));
    assert(!overlap.submit(370000,9,true,true,Mode::Overlap).wait(0,370000));
}
