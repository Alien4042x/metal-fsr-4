#include "reset_window.hpp"
#include <cassert>

int main() {
    wfGame401::ResetWindow window;
    for(unsigned profile=0;profile<5;++profile) {
        assert(!window.originalOnly(true));
        for(unsigned i=0;i<11;++i)assert(!window.originalOnly(false));
    }
    // A repeating camera cut may start with a single clear frame.
    assert(!window.originalOnly(true));
    assert(!window.originalOnly(false));
    for(unsigned i=0;i<10000;++i)assert(window.originalOnly(i%89!=88));
    assert(window.originalOnly(false));
    assert(window.originalOnly(false));
    assert(!window.originalOnly(false));
    // A later cut is independent. A fresh swap starts with no held frames.
    assert(!window.originalOnly(true));
    assert(window.originalOnly(true));
    window={};
    assert(!window.originalOnly(false));
}
