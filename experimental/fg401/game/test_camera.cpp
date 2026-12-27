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
        put3(480,1,0,0);put3(496,0,0,-1);put3(512,-860,720,360);put3(528,100,32,3);
    }
    const size_t base=rows?544:560;
    put3(base,100,32,3);
    put3(base+16,1,0,0);put3(base+32,0,-1,0);put3(base+48,0,0,1);
    put3(base+64,1720,720,0);put3(base+128,.05f,8000,0);
    put(b,base+528,1440.f/1720.f);put(b,base+548,2);
    return b;
}
int main(){
    Geometry g{20,9,10,1720,720,.05f,8000,2*std::atan(.5f),false};
    {
        Usage staging{3},cbv{2,11},camera{1,11,11};
        Usage mapped{1,0,0,11};
        assert(staging.older(mapped,10)&&mapped.older(cbv,10));
        assert(!mapped.older(staging,11)&&mapped.older(staging,12));
        assert(staging.older(cbv,10)&&cbv.older(camera,10)&&!camera.older(staging,10));
        assert(cbv.older(staging,14)&&!camera.older(staging,14));
        assert(camera.older(staging,19));
        View v{};
        auto b=sample(true);
        assert(unpack(b,1136,g,true,v)==Check::ok&&!v.rayProjection);
        put(b,1072,0);
        assert(unpack(b,1136,g,true,v)==Check::projection&&!v.offset);
        put(b,1092,0);
        assert(unpack(b,1136,g,true,v)==Check::ok&&v.rayProjection&&v.offset==544);
        auto wrong=g;wrong.fov*=.7f;
        assert(unpack(b,1136,wrong,true,v)==Check::projection&&!v.offset);
        for(unsigned offset:{1008u,1028u,1072u,1092u,672u,676u}){
            auto inconsistent=b;put(inconsistent,offset,1);
            assert(unpack(inconsistent,1136,g,true,v)==Check::projection&&!v.offset);
        }
        auto stretch=b;put(stretch,480,2);put(stretch,488,-1720);
        assert(unpack(stretch,1136,g,true,v)==Check::projection&&!v.offset);
        auto flipped=b;put(flipped,560,-1);
        assert(unpack(flipped,1136,g,true,v)==Check::basis&&!v.offset);
        auto nan=b;put(nan,504,std::numeric_limits<float>::quiet_NaN());
        assert(unpack(nan,1136,g,true,v)!=Check::ok&&!v.offset);
    }
    const Binding binding{9,10,1720,720};
    assert(binding.matches(g));
    Binding only{0,10,1720,720,true};
    assert(only.matches(g));
    std::vector<Draw> draws;
    uint64_t address=0;
    for(unsigned i=1;i<=2000;++i)assert(remember(draws,{9,11,1720,720},256*i));
    assert(draws.size()==1&&draws[0].conflict&&findView(draws,g,address));
    assert(remember(draws,only,256)&&remember(draws,only,256));
    assert(draws.size()==2&&!findView(draws,g,address)&&address==256);
    auto otherList=draws;
    otherList.push_back({binding,512,false});
    assert(std::strcmp(findView(otherList,g,address),"multiple_views")==0);
    assert(remember(draws,only,512)&&remember(draws,only,256));
    assert(std::strcmp(findView(draws,g,address),"multiple_views")==0);
    draws.clear();
    for(unsigned i=0;i<256;++i)assert(remember(draws,{9,100+i,1720,720},256));
    assert(!remember(draws,only,256)&&draws.size()==256);
    assert(remember(draws,{9,100,1720,720},512)&&draws[0].conflict);
    only.motion=11;assert(!only.matches(g));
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
        assert(decode(b,base+591,g,v)!=Check::ok&&!v.offset);
        assert(decode(b,base+592,g,v)==Check::ok);
        for(unsigned offset:{base,base+16,base+36,base+56,base+64,base+128,base+132,base+548,480u}){
            auto broken=b;
            put(broken,offset,std::numeric_limits<float>::quiet_NaN());
            assert(decode(broken,b.size(),g,v)!=Check::ok&&!v.offset);
        }
        auto flipped=b;
        put(flipped,base+36,1);
        assert(decode(flipped,flipped.size(),g,v)==Check::basis);
        auto slightlyLong=b;
        put(slightlyLong,base+16,1.003f);
        assert(decode(slightlyLong,slightlyLong.size(),g,v)==Check::ok);
        struct Output {float cameraPosition[3],cameraRight[3],cameraUp[3],cameraForward[3];} out{};
        writeCamera(out,v);
        assert(std::abs(out.cameraRight[0]-1)<1e-6&&out.cameraPosition[0]==100&&
               out.cameraUp[2]==1&&out.cameraForward[1]==1);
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
