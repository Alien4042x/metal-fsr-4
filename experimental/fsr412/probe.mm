// Standalone Metal test. Never loads the Windows providers or hooks a running game.
#include "encoder.hpp"
#include <mach-o/dyld.h>
using namespace fsr412;
constexpr unsigned W=3440,H=1440;  // Historical comparison fixture

struct Test : Encoder {
    id<MTLCommandQueue> queue;
    Buffer control;
    Test(id<MTLDevice> dev, NSString *dir, NSDictionary *graph, Pipelines pipes, unsigned rw, unsigned rh)
        : Encoder(dev,dir,graph,pipes,rw,rh,W,H) {
        queue = [dev newCommandQueue];
        check(queue != nil, @"No GPU queue");
        // Negative control only. Keep the first pass, input and dispatch fixed.
        control = [dev newBufferWithLength:weights.length options:MTLResourceStorageModeShared];
        check(scratch && weights && control, @"Buffer allocation failed");
        memset(control.contents, 0, weights.length);
        auto tex = [&](MTLPixelFormat format, unsigned w, unsigned h) {
            auto d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:NO];
            d.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
            d.storageMode = MTLStorageModeShared;
            Texture t = [dev newTextureWithDescriptor:d];
            check(t != nil, @"Texture allocation failed");
            return t;
        };
        history=tex(rgba,W,H); reprojected=tex(rgba,W,H); output=tex(rgba,W,H);
        recurrent=tex(MTLPixelFormatRGBA8Unorm,W,H);
        color=tex(rgba,rw,rh); depth=tex(MTLPixelFormatR32Float,rw,rh);
        mv=tex(MTLPixelFormatRG16Float,rw,rh);
        autoexp=tex(MTLPixelFormatR32Float,2,1); exposure=tex(MTLPixelFormatRG32Float,1,1);
        const float unity[]={1.f,0.f};
        [exposure replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:unity bytesPerRow:8];
        std::vector<uint32_t> zeros(W*H*2);
        for (Texture t in @[mv, history, recurrent, autoexp]) {
            size_t stride = t.width * (t.pixelFormat == rgba ? 8 : 4);
            [t replaceRegion:MTLRegionMake2D(0,0,t.width,t.height) mipmapLevel:0 withBytes:zeros.data() bytesPerRow:stride];
        }
        auto init=[queue commandBuffer];
        auto blit=[init blitCommandEncoder];
        [blit fillBuffer:scratch range:NSMakeRange(0,scratch.length) value:0];
        [blit endEncoding]; [init commit]; [init waitUntilCompleted];
        check(init.status == MTLCommandBufferStatusCompleted, @"Scratch init failed");
    }

    void poison() {
        std::vector<uint16_t> nan(W*H*4,0x7e00u);
        [output replaceRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0 withBytes:nan.data() bytesPerRow:W*8];
    }

    void scene(bool flip, unsigned shift=0, bool withMotion=true) {
        poison();
        unsigned w=c.renderW,h=c.renderH;
        std::vector<_Float16> pixels(w*h*4);
        std::vector<_Float16> vectors(w*h*2);
        std::vector<float> z(w*h);
        for (unsigned y=0;y<h;++y) for (unsigned x=0;x<w;++x) {
            size_t i=y*w+x;
            float u=(x+.5f)/w, v=(y+.5f)/h;
            float local=u-float(shift)/w;
            bool panel = (local>0.3f && local<0.7f && v>0.35f && v<0.65f);
            pixels[4*i]=flip?1.f-u:u; pixels[4*i+1]=v;
            pixels[4*i+2]=panel ? ((((x-shift)/5+y/5)&1) ? 1.4f : 0.06f) : 0.25f;
            pixels[4*i+3]=1.f; z[i]=panel ? .8f : .1f;
            vectors[2*i]=panel && withMotion ? -float(shift) : 0.f;
        }
        [color replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:pixels.data() bytesPerRow:w*8];
        [depth replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:z.data() bytesPerRow:w*4];
        [mv replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:vectors.data() bytesPerRow:w*4];
    }

    static double submit(id<MTLCommandBuffer> cb) {
        [cb commit]; [cb waitUntilCompleted];
        check(cb.status==MTLCommandBufferStatusCompleted,[NSString stringWithFormat:@"Dispatch failed %@",cb.error]);
        check(cb.GPUEndTime>cb.GPUStartTime && cb.GPUStartTime>0,@"Missing GPU timestamps");
        return (cb.GPUEndTime-cb.GPUStartTime)*1000.0;
    }

    double run(bool reset, bool ablate=false) {
        @autoreleasepool {
            c.reset=reset;
            auto cb=[queue commandBuffer];
            if (ablate) {
                validate();
                for(unsigned i=0;i<passes.size();++i) encodePass(cb,i,control);
            } else encode(cb);
            return submit(cb);
        }
    }

    // Isolate each pass on a separate command buffer for rough attribution.
    // These measurements include extra boundaries and are never added to frame times.
    NSArray *profile() {
        std::vector<std::vector<double>> samples(passes.size());
        validate();
        c.reset=0;
        for (int j=0;j<5;++j) for (unsigned i=0;i<passes.size();++i) @autoreleasepool {
            auto cb=[queue commandBuffer];
            encodePass(cb,i,weights);
            samples[i].push_back(submit(cb));
        }
        NSMutableArray *result=[NSMutableArray array];
        for(auto& row:samples) {
            std::sort(row.begin(),row.end());
            [result addObject:@(row[2])];
        }
        return result;
    }

    using Image=std::vector<_Float16>;
    static NSString *imageHash(const Image& im) {
        return sha([NSData dataWithBytesNoCopy:(void*)im.data() length:im.size()*sizeof(_Float16) freeWhenDone:NO]);
    }

    NSString *moving(bool useVectors) {
        scene(false);
        run(true);
        scene(false,3,useVectors);
        c.jitter[0]=-.25f; c.jitter[1]=.167f;
        run(false);
        c.jitter[0]=c.jitter[1]=0.f;
        auto im=read();
        gradient(im,false);
        return imageHash(im);
    }
    Image read() {
        Image pixels(W*H*4);
        [output getBytes:pixels.data() bytesPerRow:W*8 fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
        for (auto v:pixels) check(std::isfinite(float(v)),@"Nonfinite output");
        return pixels;
    }

    static double gradient(const Image& im, bool flip) {
        double error=0;
        for (size_t y=0;y<H;++y) for (size_t x=0;x<W;++x) {
            size_t k=(y*W+x)*4;
            float u=(x+.5f)/W,v=(y+.5f)/H;
            error+=std::abs(float(im[k])-(flip?1.f-u:u))+std::abs(float(im[k+1])-v);
        }
        error/=2*W*H;
        check(error<.02,@"Bad output gradient");
        return error;
    }

    NSDictionary *verify(unsigned samples) {
        scene(false);
        run(true);
        Image ref=read();
        double mae=gradient(ref,false);
        poison();
        run(true,true);
        Image off=read();
        unsigned changed=0;
        double delta=0;
        for(size_t i=0;i<W*H;++i) {
            double d=0;
            for(unsigned k=0;k<3;++k) d+=std::abs(float(ref[4*i+k])-float(off[4*i+k]));
            changed+=d>0;
            delta+=d;
        }
        check(changed>W*H/100,@"Output did not respond to disabling model weights");
        scene(true);
        run(true);
        double flipped=gradient(read(),true);
        scene(false);
        run(true);
        auto replay=read();
        check(memcmp(ref.data(),replay.data(),ref.size()*sizeof(_Float16))==0,@"Reset did not reproduce first frame");
        NSMutableArray *times=[NSMutableArray array];
        std::vector<double> sorted;
        for(unsigned i=0;i<samples+5;++i) {
            double ms=run(false);
            if (i>=5) { [times addObject:@(ms)]; sorted.push_back(ms); }
        }
        std::sort(sorted.begin(),sorted.end());
        double median=(sorted[samples/2]+sorted[(samples-1)/2])/2;
        auto last=read();
        double steady=gradient(last,false);
        check(memcmp(ref.data(),last.data(),ref.size()*sizeof(_Float16))!=0,@"No response to history");
        unsigned alphaNonUnity=0;
        for(size_t i=3;i<ref.size();i+=4) alphaNonUnity+=ref[i]!=1;
        NSArray *profileMS=profile();
        gradient(read(),false);
        NSString *motion=moving(true), *still=moving(false);
        check(![motion isEqual:still],@"No response to motion vectors");
        return @{@"input":@[@(c.renderW),@(c.renderH)],@"passes":@(passes.size()),
                 @"reset_rgba16f_sha256":imageHash(ref),
                 @"motion_rgba16f_sha256":motion,@"zero_mv_rgba16f_sha256":still,
                 @"reset_bit_exact":@YES,@"changed_pixels_without_inner_weights":@(changed),
                 @"mean_abs_rgb_change":@(delta/(3*W*H)),@"gradient_mae_rg":@(mae),
                 @"flipped_gradient_mae_rg":@(flipped),@"steady_gradient_mae_rg":@(steady),
                 @"isolated_pass_median_ms":profileMS,@"reset_nonunity_alpha_pixels":@(alphaNonUnity),
                 @"steady_rgba16f_sha256":imageHash(last),
                 @"warmup":@5,@"gpu_ms":times,@"median_gpu_ms":@(median),
                 @"p95_gpu_ms":@(sorted[(samples*95+99)/100-1])};
    }
};

#include "parity.hpp"

// Alternate AB and BA to limit clock drift. Each graph gets its own history
// and the same inputs. GPU timestamps cover the ten passes of one frame.
static NSDictionary *timePair(Test& a, Test& b) {
    movingScene(a,3);
    b.color=a.color; b.mv=a.mv; b.depth=a.depth; b.exposure=a.exposure; b.c=a.c;
    a.run(true); b.run(true);
    checkTexture(a.output,b.output,8,@"initial",0);
    NSMutableArray *baseline=[NSMutableArray array], *candidate=[NSMutableArray array];
    constexpr unsigned warmup=12, count=120;
    for(unsigned i=0;i<warmup+count;i++) @autoreleasepool {
        double x,y;
        if(i%2==0) { x=a.run(false); y=b.run(false); }
        else { y=b.run(false); x=a.run(false); }
        if(i>=warmup) { [baseline addObject:@(x)]; [candidate addObject:@(y)]; }
    }
    checkTexture(a.output,b.output,8,@"final",warmup+count);
    checkTexture(a.history,b.history,8,@"history",warmup+count);
    checkTexture(a.recurrent,b.recurrent,4,@"recurrent",warmup+count);
    return @{@"input":@[@(a.c.renderW),@(a.c.renderH)], @"warmup":@(warmup),
             @"baseline_gpu_ms":baseline, @"candidate_gpu_ms":candidate,
             @"final_rgba16f_sha256":a.imageHash(a.read())};
}

static int probe(int argc, char **argv) {
    @autoreleasepool {
        const bool parity=argc==4 && !strcmp(argv[2],"--parity");
        const bool timing=argc==4 && !strcmp(argv[2],"--paired");
        check(argc==2 || argc==3 || parity || timing,
              @"usage: probe graph [1..300 | --parity matrix_graph | --paired winograd_graph]");
        NSString *dir = [NSString stringWithUTF8String:argv[1]];
        NSData *manifest = readFile(dir,@"graph.json");
        NSDictionary *graph = [NSJSONSerialization JSONObjectWithData:manifest options:0 error:nil];
        check([graph[@"networks"][@"lite"][@"id"] isEqual:@"FSR4L-i8"], @"Invalid graph");
        id<MTLDevice> gpu = MTLCreateSystemDefaultDevice();
        check(gpu != nil, @"No Metal device");
        Pipelines pipes = compile(gpu, dir, graph[@"modules"]);
        fprintf(stderr, "%s, %lu pipelines ready\n", gpu.name.UTF8String, (unsigned long)pipes.count);
        if (argc==2) return 0;
        long n=0;
        NSData *second=nil;
        NSDictionary *target=nil;
        NSString *candidate=nil;
        Pipelines optimized=nil;
        if (parity || timing) {
            candidate=[NSString stringWithUTF8String:argv[3]];
            second=readFile(candidate,@"graph.json");
            target=[NSJSONSerialization JSONObjectWithData:second options:0 error:nil];
            check([graph[@"lowering"] isEqual:(timing ? @"matrix" : @"guarded")] &&
                  [target[@"lowering"] isEqual:@"matrix"] &&
                  [target[@"base_sha256"] isEqual:graph[@"base_sha256"]] &&
                  [target[@"stages"] isEqual:@[@"pass1",@"pass2",@"pass3",@"post"]],@"Expected matched graphs");
            if (timing) check(!graph[@"winograd"] && [graph[@"stages"] isEqual:target[@"stages"]] &&
                              [target[@"winograd"] isEqual:@[@"pass1",@"pass2",@"post"]] &&
                              ![sha(manifest) isEqual:sha(second)],@"Expected matrix and Winograd graphs");
            optimized=compile(gpu,candidate,target[@"modules"]);
        } else {
            char *end=nullptr;
            n=strtol(argv[2],&end,10);
            check(*end==0 && n>=1 && n<=300, @"Invalid sample count");
        }
        auto results=[NSMutableDictionary dictionary];
        struct Mode { NSString *name; unsigned w,h; };
        Mode modes[]={{@"performance",1720,720},{@"balanced",2024,847},
                      {@"quality",2293,960},{@"ultraperf",1146,480}};
        for(auto mode:modes) @autoreleasepool {
            Test test(gpu,dir,graph,pipes,mode.w,mode.h);
            NSString *key=mode.name;
            if (parity || timing) {
                Test other(gpu,candidate,target,optimized,mode.w,mode.h);
                results[key]=timing ? timePair(test,other) : verifyMotion(test,other);
                fprintf(stderr,"%s %s\n",key.UTF8String,timing ? "120 pairs timed" : "12 frames matched");
            } else {
                results[key]=test.verify((unsigned)n);
                fprintf(stderr,"%s median %.3f ms\n",key.UTF8String,[results[key][@"median_gpu_ms"] doubleValue]);
            }
        }
        uint32_t loaded=_dyld_image_count();
        check(loaded>0,@"Cannot enumerate loaded images");
        for(uint32_t i=0;i<loaded;++i) {
            const char *path=_dyld_get_image_name(i);
            check(path && !strstr(path,"/MetalFX.framework/"),@"Missing image path or MetalFX framework loaded");
        }
        NSDictionary *report=@{@"device":gpu.name,@"model":graph[@"networks"][@"lite"][@"id"],
            @"display":@[@(W),@(H)],@"metalFX_loaded":@NO,@"variants":results,
            @"graph_sha256":sha(manifest),@"pipelines":@(pipes.count),@"lowering":graph[@"lowering"]};
        if (parity || timing) {
            NSMutableDictionary *paired=[report mutableCopy];
            paired[@"candidate_sha256"]=sha(second);
            report=paired;
        }
        NSData *bytes=[NSJSONSerialization dataWithJSONObject:report options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:nil];
        check(bytes && fwrite(bytes.bytes,1,bytes.length,stdout)==bytes.length,@"JSON write failed");
        putchar('\n');
    }
    return 0;
}

int main(int argc, char **argv) {
    try { return probe(argc,argv); }
    catch (const std::exception& e) { fprintf(stderr,"%s\n",e.what()); return 1; }
}
