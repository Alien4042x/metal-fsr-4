#include "abi.hpp"
#include <cassert>
#include <initializer_list>

int main() {
    using namespace tail401;
    Schedule original{};
    for (unsigned p=earlyFirst;p<=last;++p)
        if (translated(p)) original.groups[p]=grid(p);
    assert(original.valid());
    // Recorded SDK dispatches. Border clears can require more work at 1080p.
    for (auto g:{Grid{4,80,1},Grid{8,144,1}}) assert(validDispatch(2,g));
    assert(validDispatch(155,{322,1,1}) && validDispatch(155,{94,1,1}));
    assert(matchesTensor(2,{4,80,1},128,80));
    assert(matchesTensor(154,{15,272,1},480,272));
    assert(matchesTensor(188,{30,540,1},960,540));
    assert(!matchesTensor(154,{15,270,1},480,272));
    assert(!matchesTensor(2,{4,80,1},129,80));
    assert(!matchesTensor(188,{31,540,1},961,540));
    assert(!validDispatch(154,{31,540,1}));
    assert(!validDispatch(188,{30,541,1}));
    assert(!validDispatch(155,{637,1,1}));
    assert(!validDispatch(28,{5189,1,1}));
    assert(!validDispatch(150,{1,1,1}));
    for (unsigned p=earlyFirst;p<=last;++p) {
        if (!translated(p)) continue;
        auto broken=original;
        broken.groups[p].x=0;
        assert(!broken.valid());
        broken=original;
        ++broken.groups[p].z;
        assert(!broken.valid());
    }
    original.groups[last]={15,272,1};
    assert(!original.valid());
    original.groups[first]=original.groups[last];
    assert(original.valid());
}
