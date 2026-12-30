#include "extent.hpp"
#include "camera.hpp"
#include "reset_window.hpp"
#include <cassert>

using namespace wfGame401::extent;

#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
static void checkCamera(){
    using namespace wfCamera401;
    History history;
    wfGame401::ResetWindow cuts;
    unsigned frame=0;
    Size previous{};
    for(auto size:{Size{960,540},Size{960,540},Size{1152,648},Size{1024,576},Size{1024,576}}){
        const auto w=size.width,h=size.height;
        const bool changed=previous.width!=w||previous.height!=h;
        Geometry g{frame++,9,10,w,h,.05f,8000,2*std::atan(.5f),changed};
        assert(render(1920,1080,w,h,true));
        assert(cuts.originalOnly(previous.width&&changed)==(frame>=4));
        // Row-packed +Y camera with matching screen-to-world rays.
        Bytes b{};
        auto put=[&](size_t at,float f){std::memcpy(b.data()+at,&f,sizeof(f));};
        put(480,1);put(488,-.5f*w);put(504,float(h));put(516,-1);put(520,.5f*h);
        put(560,1);put(580,-1);put(600,1);
        put(608,float(w));put(612,float(h));put(672,g.nearPlane);put(676,g.farPlane);
        View v{};
        assert(unpack(b,1136,g,true,v)==Check::ok && v.rayProjection);
        assert(history.observe(g,v)==!changed);
        if(changed){
            put(608,float(previous.width));
            assert(unpack(b,1136,g,true,v)==Check::extent);
        }
        previous=size;
    }
}
#endif

int main(){
    assert(render(3440,1440,2293,960,false));
    assert(render(3440,1440,2024,847,false));
    assert(render(3440,1440,1720,720,false));
    assert(render(3440,1440,1146,480,false));
    assert(!render(3440,1440,3440,1440,false));
    assert(!render(0,0,0,0,true));
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    for(auto output:{Size{1280,720},Size{1366,768},Size{1920,1080},Size{1920,1200},
                     Size{2560,1440},Size{3440,1440},Size{3840,2160}}){
        const auto w=output.width,h=output.height;
        const auto max=maximum(w,h);
        assert(render(w,h,max.width,max.height,false));
        assert(render(w,h,w*10/17,(h*10+16)/17,false));
        assert(render(w,h,w/2,h/2,false));
        assert(render(w,h,(w+2)/3,h/3,false));
        assert(!render(w,h,max.width+1,max.height,true));
        assert(!render(w,h,w/3,h/3-1,true));
        assert(!render(w,h,w/2,h/3,true));
        assert(!render(w,h,w,h,true));
    }
    assert(!display(1278,720) && !display(1280,718) && !display(3842,2160) && !display(3840,2162));
    assert(!display(1921,1080) && !display(1920,1081));
    assert(!render(1920,1080,1152,648,false));
    assert(!render(1920,1080,1152,664,true));
    struct Desc { unsigned Width,Height,Format; struct {unsigned Count;} SampleDesc; };
    const Desc original{1920,1080,28,{1}};
    assert(matches(original,original));
    assert(!matches(original,Desc{2560,1440,28,{1}}));
    assert(!matches(original,Desc{1920,1080,87,{1}}));
    assert(!matches(original,Desc{1920,1080,28,{2}}));
    assert(!matches(original,Desc{}));
    checkCamera();
#else
    assert(!render(1920,1080,960,540,false));
    assert(!render(3440,1440,2294,960,false));
    assert(!render(3440,1440,1720,721,true));
#endif
}
