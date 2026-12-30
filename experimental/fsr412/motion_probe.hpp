#pragma once

#include <cmath>
#include <cstdio>
#include <cstring>

namespace fsr412 {
// Diagnostic only. Inputs are validated R32 depth (inverted) and RG16F
// motion planes in shared storage. Never map an extra resource or save pixels.
inline void sampleMotion(const Fsr4FrameParams& p,unsigned frame,const void* depth,const void* motion) {
    // A 160 x 200 display-pixel window just above the center, in logical
    // render coordinates. Physical pitches can differ, especially on D32S8.
    const unsigned x0=(p.width/2-80)*p.renderWidth/p.width;
    const unsigned x1=(p.width/2+80)*p.renderWidth/p.width;
    const unsigned y0=(p.height/2-210)*p.renderHeight/p.height;
    const unsigned y1=(p.height/2-10)*p.renderHeight/p.height;
    auto depthAt=[&](unsigned x,unsigned y){
        float z;
        std::memcpy(&z,static_cast<const unsigned char*>(depth)+y*p.pitch[1]+4*x,sizeof(z));
        return z;
    };
    float lo=1, hi=0;
    unsigned invalidDepth=0;
    for(unsigned y=y0;y<y1;++y) for(unsigned x=x0;x<x1;++x) {
        float z=depthAt(x,y);
        if(!(z>=0 && z<=1)){++invalidDepth;continue;}
        lo=std::fmin(lo,z);
        hi=std::fmax(hi,z);
    }
    if(!(hi>lo)) {
        std::fprintf(stderr,"LITE_MOTION frame=%u render=%ux%u split=0 invalid_z=%u\n",
                     frame,p.renderWidth,p.renderHeight,invalidDepth);
        return;
    }
    // This split is a depth heuristic, not object identification. Log the
    // counts and range so a mixed or empty region can be rejected offline.
    struct Group {
        unsigned count=0, valid=0, moving=0;
        double x=0, dx=0, dy=0, speed=0;
        double mean(double sum) const {return valid ? sum/valid : NAN;}
    } nearGroup,farGroup;
    const float mid=lo+(hi-lo)*.5f;
    for(unsigned y=y0;y<y1;++y) for(unsigned x=x0;x<x1;++x) {
        const float z=depthAt(x,y);
        if(!(z>=0 && z<=1))continue;
        auto& g=z>mid ? nearGroup : farGroup;
        ++g.count;
        g.x+=(x+.5-p.jx)*p.width/p.renderWidth-p.width*.5;
        _Float16 v[2];
        std::memcpy(v,static_cast<const unsigned char*>(motion)+y*p.pitch[2]+4*x,sizeof(v));
        const float dx=float(v[0])*p.mvx*p.width,dy=float(v[1])*p.mvy*p.height;
        const float speed=std::hypot(dx,dy);
        if(!std::isfinite(speed))continue;
        ++g.valid;
        g.dx+=dx;g.dy+=dy;g.speed+=speed;
        if(speed>=.125f)++g.moving;
    }
    const auto& n=nearGroup;
    const auto& f=farGroup;
    std::fprintf(stderr,"LITE_MOTION frame=%u render=%ux%u reset=%u split=1 z=%g,%g invalid_z=%u "
                 "near_n=%u near_valid=%u near_moving=%u near_x=%.4f near_mv=%.4f,%.4f near_speed=%.4f "
                 "far_n=%u far_valid=%u far_moving=%u far_speed=%.4f\n",
                 frame,p.renderWidth,p.renderHeight,p.reset,lo,hi,invalidDepth,
                 n.count,n.valid,n.moving,n.count?n.x/n.count:NAN,n.mean(n.dx),n.mean(n.dy),n.mean(n.speed),
                 f.count,f.valid,f.moving,f.mean(f.speed));
}
}
