#pragma once
// KCD2 Engine/Shaders.pak, Shaders/HWScripts/CryFX/FXConstantDefs.cfi:130-173.
// Interpret a bounded snapshot only. Never infer a camera from arbitrary bytes.
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

namespace wfCamera401 {
struct Vec { float x,y,z; };
inline Vec sub(Vec a,Vec b){return {a.x-b.x,a.y-b.y,a.z-b.z};}
inline Vec scale(Vec a,float f){return {a.x*f,a.y*f,a.z*f};}
inline float dot(Vec a,Vec b){return a.x*b.x+a.y*b.y+a.z*b.z;}
inline bool close(Vec a,Vec b,float e=.01f){auto d=sub(a,b);return dot(d,d)<=e*e;}
inline bool unit(Vec v){return std::abs(dot(v,v)-1)<.01f;}
inline Vec normalized(Vec v){return scale(v,1.f/std::sqrt(dot(v,v)));}
inline Vec cross(Vec a,Vec b){return {a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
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
    bool rayProjection=false;
};
// Keep recently bound CBVs ahead of unrelated uploads, especially when
// the engine reuses GPU addresses without calling GetGPUVirtualAddress.
// The total resource count and byte limits still apply to every class.
struct Usage {
    uint64_t last=0;
    unsigned bound=0,view=0,mapped=0;
    unsigned priority(unsigned frame)const{
        if(view&&frame+1-view<=8)return 3;
        if(bound&&frame+1-bound<=3)return 2;
        if(mapped&&frame+1-mapped<=1)return 1;
        return 0;
    }
    bool older(const Usage& other,unsigned frame)const{
        const unsigned a=priority(frame),b=other.priority(frame);
        return a==b?last<other.last:a<b;
    }
};
constexpr size_t snapshotBytes=1152; // 1136 for KCD2 row packing, 1152 for padded columns
using Bytes=std::array<unsigned char,snapshotBytes>;
enum class Check {ok,extent,projection,basis,origin,ray,ambiguous,shortBuffer};
inline const char* reason(Check c){
    static constexpr const char* names[]={"candidate","extent","projection","basis","origin","ray","ambiguous","short"};
    return names[unsigned(c)];
}
inline Check unpack(const Bytes& data,size_t n,const Geometry& g,bool rows,View& v){
    v={};
    const unsigned base=rows?544:560;
    if(n<base+592)return Check::shortBuffer;
    auto f=[&](size_t byte){float value;std::memcpy(&value,data.data()+byte,4);return value;};
    auto vec=[&](size_t byte){return Vec{f(byte),f(byte+4),f(byte+8)};};
    if(!g.width||!g.height||f(base+64)!=float(g.width)||f(base+68)!=float(g.height))return Check::extent;
    const auto matchesValue=[](float a,float b){return std::isfinite(a)&&std::isfinite(b)&&b>0&&std::abs(a/b-1)<.005f;};
    // Diagonal terms are invariant under transposition. Check vertical FOV
    // and aspect independently from the render viewport.
    // CV_WindGridOffset occupies one float4 after CV_FrustumPlaneEquation.
    const float y=std::abs(f(base+528+20)),x=std::abs(f(base+528));
    // The KCD2 prepass can leave both projection diagonals empty. In that
    // case only, independently check the scales of the screen-to-world rays.
    const bool rays=rows&&x==0&&y==0&&f(base+464)==0&&f(base+484)==0;
    if(!matchesValue(f(base+128),g.nearPlane)||!matchesValue(f(base+132),g.farPlane)||
       !(g.fov>0&&g.fov<3.141593f))return Check::projection;
    const float expectedY=1.f/std::tan(g.fov*.5f),aspect=float(g.width)/float(g.height);
    if(!rays&&(!(x>0)||!matchesValue(y,expectedY)||!matchesValue(y/x,aspect)))return Check::projection;
    // VolumeLighting.cfi:809-810 uses -CV_CameraFrontVector for positive depth.
    const Vec position=vec(base),right=vec(base+16),forward=scale(vec(base+32),-1),up=vec(base+48);
    if(!unit(right)||!unit(up)||!unit(forward)||std::abs(dot(right,up))>=.01f||
       std::abs(dot(right,forward))>=.01f||std::abs(dot(up,forward))>=.01f||
       dot(cross(right,up),forward)>-.98f)return Check::basis;
    // Common.cfi:196-211 reconstructs a world position from pixel XY, linear
    // depth and translation. Confirm the origin, center ray and both signs.
    auto column=[&](unsigned j){
        auto at=[&](unsigned i){return f(480+4*(rows?4*i+j:4*j+i));};
        return Vec{at(0),at(1),at(2)};
    };
    if(!close(position,column(3)))return Check::origin;
    Vec dx=column(0),dy=column(1);
    auto center=sub(sub(column(2),scale(dx,-.5f*g.width)),scale(dy,-.5f*g.height));
    if(!agrees(center,forward)||!agrees(dx,right)||!agrees(scale(dy,-1),up))return Check::ray;
    if(rays){
        // Common.cfi multiplies (pixelX, pixelY, 1) by linear depth.
        // Taking ratios cancels the scale of that depth and the world units.
        const float z=dot(center,normalized(forward));
        const float halfX=.5f*g.width*dot(dx,normalized(right));
        const float halfY=-.5f*g.height*dot(dy,normalized(up));
        if(!(halfY>0)||!matchesValue(z/halfY,expectedY)||!matchesValue(halfX/halfY,aspect))
            return Check::projection;
    }
    v={position,vec(464),normalized(right),normalized(up),normalized(forward),base,rays};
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
    // SuperResolution_PrePass writes the FSR motion RTV alone. Its depth
    // comes from an SRV. For an MRT pass still require the matching DSV.
    bool motionOnly=false;
    bool matches(const Geometry& g)const{
        return (motionOnly?!depth:(depth&&depth==g.depth))&&motion&&depth!=motion&&motion==g.motion&&
               width==g.width&&height==g.height;
    }
};
// Resolve needs one unique CBV per target, or proof of a conflict. Hundreds
// of object draws with different CBVs on an unrelated target need one entry.
struct Draw {
    Binding target{};
    uint64_t address=0;
    bool conflict=false;
};
inline bool remember(std::vector<Draw>& draws,Binding target,uint64_t address){
    for(auto& d:draws){
        const auto& t=d.target;
        if(t.depth!=target.depth||t.motion!=target.motion||t.width!=target.width||
           t.height!=target.height||t.motionOnly!=target.motionOnly)continue;
        if(d.address!=address)d.conflict=true;
        return true;
    }
    if(draws.size()>=256)return false;
    draws.push_back({target,address,false});
    return true;
}
inline const char* findView(const std::vector<Draw>& draws,const Geometry& frame,uint64_t& address){
    address=0;
    for(const auto& d:draws)if(d.target.matches(frame)){
        if(!d.address)return "unresolved_view";
        if(d.conflict||(address&&address!=d.address))return "multiple_views";
        address=d.address;
    }
    return address?nullptr:"no_matching_draw";
}
template<class Prepare> inline void writeCamera(Prepare& out,const View& view){
    auto put=[](float* to,Vec v){to[0]=v.x;to[1]=v.y;to[2]=v.z;};
    put(out.cameraPosition,view.position);
    put(out.cameraRight,view.right);
    put(out.cameraUp,view.up);
    put(out.cameraForward,view.forward);
}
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
