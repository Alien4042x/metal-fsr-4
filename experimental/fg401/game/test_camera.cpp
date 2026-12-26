#include "camera.hpp"
#include <cassert>
#include <limits>
#include <cstdio>

using namespace wfCamera401;
static void put(Bytes& b,size_t at,float f){std::memcpy(b.data()+at,&f,4);}
// Build two independent byte layouts with a +Y looking, +Z up CryEngine
// camera. The front vector stored by the shader points towards the viewer.
static Bytes sample(bool rows){
    Bytes b{};
    auto put3=[&](size_t at,float x,float y,float z){put(b,at,x);put(b,at+4,y);put(b,at+8,z);};
    put3(464,1,1,1);
    if(rows){
        put3(480,1,0,-860);put(b,492,100);
        put3(496,0,0,720);put(b,508,32);
        put3(512,0,-1,360);put(b,524,3);
    }else{
        put3(480,1,0,0);put3(492,0,0,-1);put3(504,-860,720,360);put3(516,100,32,3);
    }
    const size_t base=rows?544:560;
    put3(base,100,32,3);
    put3(base+16,1,0,0);put3(base+32,0,-1,0);put3(base+48,0,0,1);
    put3(base+64,1720,720,0);put3(base+128,.05f,8000,0);
    put(b,base+512,1440.f/1720.f);put(b,base+532,2);
    return b;
}
int main(){
    Geometry g{20,9,10,1720,720,.05f,8000,2*std::atan(.5f),false};
    const Binding binding{9,10,1720,720};
    assert(binding.matches(g));
    auto mismatch=g;
    mismatch.depth=0;assert(!binding.matches(mismatch));
    mismatch=g;mismatch.motion=99;assert(!binding.matches(mismatch));
    mismatch=g;mismatch.width=1721;assert(!binding.matches(mismatch));
    for(bool rows:{true,false}){
        auto b=sample(rows);
        View v{};
        const unsigned base=rows?544:560;
        assert(decode(b,b.size(),g,v)==Check::ok&&v.offset==base);
        assert(close(v.position,{100,32,3})&&close(v.forward,{0,1,0}));
        assert(close(v.right,{1,0,0})&&close(v.up,{0,0,1}));
        assert(decode(b,base+575,g,v)!=Check::ok&&!v.offset);
        for(unsigned offset:{base,base+16,base+36,base+56,base+64,base+128,base+132,base+532,480u}){
            auto broken=b;
            put(broken,offset,std::numeric_limits<float>::quiet_NaN());
            assert(decode(broken,b.size(),g,v)!=Check::ok&&!v.offset);
        }
        auto flipped=b;
        put(flipped,base+36,1);
        assert(decode(flipped,flipped.size(),g,v)==Check::ray);
        auto wrong=g;wrong.fov*=.7f;
        assert(decode(b,b.size(),wrong,v)!=Check::ok);
        wrong=g;wrong.nearPlane=.1f;
        assert(decode(b,b.size(),wrong,v)!=Check::ok);
        assert(decode(b,b.size(),g,v)==Check::ok);
        History h{};
        auto next=g;assert(!h.observe(next,v));
        ++next.frame;assert(!h.observe(next,v)); // previous position does not match
        v.previous=v.position;
        ++next.frame;assert(h.observe(next,v));
        assert(!h.observe(next,v)); // repeated frame ID
        next.frame+=2;assert(!h.observe(next,v));
        ++next.frame;next.reset=true;assert(!h.observe(next,v));
        ++next.frame;next.reset=false;next.width++;assert(!h.observe(next,v));
    }
    std::puts("camera checks passed");
}
