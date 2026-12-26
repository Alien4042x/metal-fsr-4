"""Build an isolated Cube upscaler for the exact 2:1 neural grid."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode=True
import cube

root=cube.app.PROJECT
out=root/'.local/fg401/async-check'
runtime=root/'src/runtime'
shader=Path('shaders/fsr4_metal_temporal.metal')
need=cube.overlap.need


def once(src,old,new):
    need(src.count(old)==1,'source mismatch '+old[:60])
    return src.replace(old,new)


def metal(src,cache):
    # At exactly 2x the four half-pixel weights are binary fractions. Clamp
    # the continuous position before floor, as in native_resize16. Keep the
    # four additions in the same order and the intermediate FP16 rounding.
    i=src.index('    uint networkPixel=')
    j=src.index('    float ep=',i)
    src=src[:i]+r'''    const uint2 dim=uint2(W,H)/2;
    const uint stride=(dim.x+7u)&~7u;
    const float2 at=clamp(float2(i%W,i/W)*.5f-.25f,0.f,float2(dim-1u));
    const uint2 lo=uint2(at),hi=min(lo+1u,dim-1u);
    const float2 f=at-float2(lo);
    const uint offsets[4]={lo.y*stride+lo.x,lo.y*stride+hi.x,hi.y*stride+lo.x,hi.y*stride+hi.x};
    const float w[4]={(1.f-f.x)*(1.f-f.y),f.x*(1.f-f.y),(1.f-f.x)*f.y,f.x*f.y};
    float params[8];
    for(uint k=0;k<2;k++){
        float4 v=0;
        for(uint q=0;q<4;q++){
            half4 vals=as_type<half4>(vload4(network+8*offsets[q]+4*k));
            v+=float4(vals)*w[q];
        }
        float4 rounded=float4(half4(v));
        for(uint c=0;c<4;c++)params[4*k+c]=rounded[c];
    }
''' +src[j:]
    if not cache:return src
    src=once(src,' device uchar* output;',' device uchar* output;\n device float4* cached;')
    src=once(src,'float3 inputColor(int2 p){','float3 convertInput(int2 p){')
    src=once(src,'float3 ycc(float3 c)',r'''float3 inputColor(int2 p){
    p=clamp(p,int2(0,0),int2(RW-1,RH-1));
    return cached[uint(p.y)*RW+uint(p.x)].xyz;
}
void precache(uint i){
    cached[i]=float4(convertInput(int2(i%RW,i/RW)),0.f);
}
float3 ycc(float3 c)''')
    need(src.count('output [[buffer(12)]],')==3 and src.count('recurrent,output};')==3,'temporal bindings')
    src=src.replace('output [[buffer(12)]],','output [[buffer(12)]],device float4* cached [[buffer(13)]],')
    src=src.replace('recurrent,output};','recurrent,output,cached};')
    start=src.index('kernel void native_prepare(')
    end=src.index('kernel void native_reconstruct(',start)
    kernel=src[start:end].replace('native_prepare','native_precache').replace('t.prepare(i);','t.precache(i);')
    return src[:start]+kernel+src[start:]


def native(src,cache):
    src=once(src,'  auto cmd=[queue commandBuffer];',r'''  need(p.width==3440&&p.height==1440&&capHeight==720,"Cube requires 3440x1440 cap720");
  auto cmd=[queue commandBuffer];''')
    src=once(src,'feature,prepared,neural,history','feature,prepared,cappedNeural,history')
    src=once(src,'resize(cappedNeural,neural,nw,nh,p.width,p.height);','')
    if cache:
        src=once(src,'prepare,reconstruct,sharpen,resize16;', 'prepare,reconstruct,sharpen,resize16,precache;')
        src=once(src,'prepare=pipeline(@"native_prepare");',
                 'precache=pipeline(@"native_precache");prepare=pipeline(@"native_prepare");')
        src=once(src,'   [enc dispatchThreads:MTLSizeMake(size_t(p.width)*p.height,1,1)',
                 '''   [enc setBuffer:neural offset:0 atIndex:13];
   const auto pixels=pipeline==precache?size_t(p.renderWidth)*p.renderHeight:size_t(p.width)*p.height;
   [enc dispatchThreads:MTLSizeMake(pixels,1,1)''')
        src=once(src,'  temporal(prepare);','  temporal(precache);\n  temporal(prepare);')
    src=once(src,'  temporal(reconstruct);','  temporal(reconstruct);\n  if(!frames)fprintf(stderr,"CUBE_TEMPORAL fused=1 cache='+str(int(cache))+'\\n");\n  ')
    return src


def combine(ms,mm):
    # One physical SIMD quad per capped 2x2 cell, row-major in each quad.
    # The 3440x1440 guard and 32-wide groups ensure all lanes participate.
    ms=once(ms,'void prepare(uint i){if(i>=W*H)return;int2 pixel=int2(i%W,i/W);',
        '''void prepare(uint tid){
    const uint cell=tid>>2u;
    const uint dx=cell%(W/2),dy=cell/(W/2);
    int2 pixel=int2(2*dx+(tid&1u),2*dy+((tid>>1u)&1u));
    const uint i=uint(pixel.y)*W+uint(pixel.x);''')
    i=ms.index('    uint featurePixel=')
    j=ms.index('\n}',i)
    ms=ms[:i]+'''    const uint featurePixel=dy*(((W/2)+7u)&~7u)+dx;
    for(uint k=0;k<8;k+=4){
        float4 v=float4(fromHalf(bits[k]),fromHalf(bits[k+1]),fromHalf(bits[k+2]),fromHalf(bits[k+3]));
        float4 avg=0;
        avg+=quad_broadcast(v,0)*.25f;
        avg+=quad_broadcast(v,1)*.25f;
        avg+=quad_broadcast(v,2)*.25f;
        avg+=quad_broadcast(v,3)*.25f;
        if((tid&3u)==0){
            ushort4 stored=as_type<ushort4>(half4(avg));
            for(uint c=0;c<4;++c)features[featurePixel*8+k+c]=stored[c];
        }
    }'''+ms[j:]
    mm=once(mm,'feature=buffer(pad*16);neural=','neural=')
    mm=once(mm,'cappedFeature=buffer(capPixels*16);','feature=cappedFeature=buffer(capPixels*16);')
    mm=once(mm,'resize(feature,cappedFeature,p.width,p.height,nw,nh);','')
    mm=once(mm,'  auto resize=[&]', '  [[maybe_unused]] auto resize=[&]')
    mm=once(mm,'CUBE_TEMPORAL fused=1 cache=1','CUBE_TEMPORAL fused=2 cache=1')
    return ms,mm


def build(mode):
    assets=cube.app.inputs()['assets']
    reference=root/'src'/shader
    need(reference.read_bytes()==(assets/shader).read_bytes(),'shader drift in staging')
    cache=mode in ('cache','combo')
    ms=metal(reference.read_text(),cache)
    mm=native((runtime/'fsr4_full_metal_register_final.mm').read_text(),cache)
    if mode=='combo':ms,mm=combine(ms,mm)
    dest=out/mode
    dest.mkdir()
    shutil.copytree(assets,dest/'assets')
    (dest/'assets'/shader).write_text(ms)
    subprocess.run(['xcrun','clang++','-std=c++17','-arch','arm64','-O3','-fobjc-arc',
                    '-fvisibility=hidden','-dynamiclib','-Wall','-Wextra','-Werror','-I',runtime,
                    '-x','objective-c++','-','-framework','Foundation','-framework','Metal',
                    '-o',dest/'native.dylib'],input=mm.encode(),check=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('join','cache','combo'))
    build(parser.parse_args().mode)
