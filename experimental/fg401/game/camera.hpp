#pragma once
// KCD2 Engine/Shaders.pak, Shaders/HWScripts/CryFX/FXConstantDefs.cfi:130-173.
// Interpret a bounded snapshot only. Never infer a camera from arbitrary bytes.
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>

namespace wfCamera401 {
struct Vec { float x,y,z; };
inline Vec sub(Vec a,Vec b){return {a.x-b.x,a.y-b.y,a.z-b.z};}
inline Vec scale(Vec a,float f){return {a.x*f,a.y*f,a.z*f};}
inline float dot(Vec a,Vec b){return a.x*b.x+a.y*b.y+a.z*b.z;}
inline bool close(Vec a,Vec b,float e=.01f){auto d=sub(a,b);return dot(d,d)<=e*e;}
inline bool unit(Vec v){return std::abs(dot(v,v)-1)<.01f;}
inline bool agrees(Vec ray,Vec axis){
    const float len=std::sqrt(dot(ray,ray));
    return len>0 && std::isfinite(len) && dot(ray,axis)/len>.998f;
}
struct Geometry {
    uint64_t frame=0,depth=0,motion=0;
    unsigned width=0,height=0;
    float nearPlane=0,farPlane=0,fov=0;
    bool reset=false;
};
struct View {
    Vec position{},previous{},right{},up{},forward{};
    unsigned offset=0;
};
constexpr size_t snapshotBytes=1136; // largest packing through CV_ProjMatrUnjittered
using Bytes=std::array<unsigned char,snapshotBytes>;
enum class Check {ok,extent,projection,basis,origin,ray,ambiguous,shortBuffer};
inline const char* reason(Check c){
    static constexpr const char* names[]={"candidate","extent","projection","basis","origin","ray","ambiguous","short"};
    return names[unsigned(c)];
}
inline Check unpack(const Bytes& data,size_t n,const Geometry& g,bool rows,View& v){
    const unsigned base=rows?544:560;
    if(n<base+576)return Check::shortBuffer;
    auto f=[&](size_t byte){float value;std::memcpy(&value,data.data()+byte,4);return value;};
    auto vec=[&](size_t byte){return Vec{f(byte),f(byte+4),f(byte+8)};};
    if(!g.width||!g.height||f(base+64)!=float(g.width)||f(base+68)!=float(g.height))return Check::extent;
    const auto matchesValue=[](float a,float b){return std::isfinite(a)&&std::isfinite(b)&&b>0&&std::abs(a/b-1)<.005f;};
    // Diagonal terms are invariant under transposition. Check vertical FOV
    // and aspect independently from the render viewport.
    const float y=std::abs(f(base+512+20)),x=std::abs(f(base+512));
    if(!matchesValue(f(base+128),g.nearPlane)||!matchesValue(f(base+132),g.farPlane)||
       !(g.fov>0&&g.fov<3.141593f)||!matchesValue(y,1.f/std::tan(g.fov*.5f))||
       !matchesValue(y/x,float(g.width)/float(g.height)))return Check::projection;
    // VolumeLighting.cfi:809-810 uses -CV_CameraFrontVector for positive depth.
    const Vec position=vec(base),right=vec(base+16),forward=scale(vec(base+32),-1),up=vec(base+48);
    if(!unit(right)||!unit(up)||!unit(forward)||std::abs(dot(right,up))>=.01f||
       std::abs(dot(right,forward))>=.01f||std::abs(dot(up,forward))>=.01f)return Check::basis;
    // Common.cfi:196-211 reconstructs a world position from pixel XY, linear
    // depth and translation. Confirm the origin, center ray and both signs.
    auto column=[&](unsigned j){
        auto at=[&](unsigned i){return f(480+4*(rows?4*i+j:3*j+i));};
        return Vec{at(0),at(1),at(2)};
    };
    if(!close(position,column(3)))return Check::origin;
    Vec dx=column(0),dy=column(1);
    auto center=sub(sub(column(2),scale(dx,-.5f*g.width)),scale(dy,-.5f*g.height));
    if(!agrees(center,forward)||!agrees(dx,right)||!agrees(scale(dy,-1),up))return Check::ray;
    v={position,vec(464),right,up,forward,base};
    return Check::ok;
}
inline Check decode(const Bytes& data,size_t n,const Geometry& g,View& out){
    out={};View a{},b{};
    const auto ca=unpack(data,n,g,true,a),cb=unpack(data,n,g,false,b);
    if(ca==Check::ok&&cb==Check::ok)return Check::ambiguous;
    if(ca==Check::ok||cb==Check::ok){out=ca==Check::ok?a:b;return Check::ok;}
    return ca==Check::extent&&cb!=Check::shortBuffer?cb:ca;
}
struct Binding {
    uint64_t depth=0,motion=0;
    unsigned width=0,height=0;
    bool matches(const Geometry& g)const{
        return depth&&motion&&depth!=motion&&depth==g.depth&&motion==g.motion&&
               width==g.width&&height==g.height;
    }
};
struct History {
    Geometry last{};
    Vec position{};
    bool known=false;
    bool observe(const Geometry& g,const View& current){
        const bool linked=known&&!g.reset&&g.frame&&last.frame==g.frame-1&&
            last.width==g.width&&last.height==g.height&&close(current.previous,position);
        last=g;position=current.position;known=true;
        return linked;
    }
};
}
