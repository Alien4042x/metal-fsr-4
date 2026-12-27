#pragma once

namespace wfGame401 {
// A single camera cut or profile switch still uses the normal SDK reset.
// Repeated cuts have no useful frame pair. A one-frame gap in the middle
// of a burst must not turn interpolation back on for just that frame.
struct ResetWindow {
    unsigned remaining=0;
    bool paused=false;

    bool originalOnly(bool reset) {
        if(reset) {
            paused=paused || remaining!=0;
            remaining=2;
        } else if(remaining) {
            --remaining;
        } else {
            paused=false;
        }
        return paused;
    }
};
}
