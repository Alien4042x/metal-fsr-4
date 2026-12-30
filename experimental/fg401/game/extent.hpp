#pragma once
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
#include "../../../src/runtime/fg402_extents.hpp"
#include "../../../src/runtime/fsr4_lite_contract.hpp"
#endif

namespace wfGame401::extent {
inline bool display(unsigned width,unsigned height){
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    return tail401::supportsDisplay(width,height);
#else
    return width==3440 && height==1440;
#endif
}

template<class Desc> bool matches(const Desc& initial,const Desc& current){
    return current.Width==initial.Width && current.Height==initial.Height &&
           current.Format==initial.Format && current.SampleDesc.Count==1;
}

struct Size { unsigned width,height; };
inline Size maximum(unsigned width,unsigned height){
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    // A rounded Quality ratio followed by ceil can add one pixel even
    // on a divisible axis. Reserve that row/column before SDK startup.
    return {width*2/3+1,height*2/3+1};
#else
    return {width*2/3,height*2/3};
#endif
}

inline bool render(unsigned width,unsigned height,unsigned rw,unsigned rh,bool dynamic){
    if(!display(width,height))return false;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    const auto limit=maximum(width,height);
    if(rw>limit.width || rh>limit.height)return false;
    if(!dynamic && rw>=width*2/3 && rh>=height*2/3)return true;
    return wfLite::frame(width,height,rw,rh,dynamic);
#else
    (void)dynamic;
    return (rw==2293&&rh==960)||(rw==2024&&rh==847)||
           (rw==1720&&rh==720)||(rw==1146&&rh==480);
#endif
}
}
