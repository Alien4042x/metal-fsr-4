#include "input_pacing.hpp"
#include <cassert>
int main() {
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
}
