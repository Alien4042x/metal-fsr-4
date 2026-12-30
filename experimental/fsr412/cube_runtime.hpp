#pragma once
// Same PE/Unix packet and page mapping checks as the existing Wine transport.
// Shared by the packaged Metal library and the standalone Cube checks.
#include "encoder.hpp"
#include "../../src/runtime/fsr4_model_presets.hpp"
#ifdef WF_FSR412_MOTION_PROBE
#include "motion_probe.hpp"
#endif

namespace fsr412 {
#ifdef WF_FSR412_INLINE_DEPTH
static constexpr unsigned cubeDepthFormat=41; // DXGI_FORMAT_R32_FLOAT
#else
static constexpr unsigned cubeDepthFormat=44; // DXGI_FORMAT_R24G8_TYPELESS
static const char* depthSource=R"MSL(
#include <metal_stdlib>
using namespace metal;
kernel void prepareDepth(device const uint* plane [[buffer(0)]], constant uint4& layout [[buffer(1)]],
                      texture2d<float, access::write> z [[texture(0)]], uint2 p [[thread_position_in_grid]]) {
    // The prepass probes one neighbour beyond the active viewport. With
    // reverse Z an old, larger viewport must never win the depth test.
    if (p.x>layout.y || p.y>layout.z || p.x>=z.get_width() || p.y>=z.get_height()) return;
    float depth=0.f;
    if (p.x<layout.y && p.y<layout.z) {
        const uint bits=plane[p.y*layout.x+p.x];
        // Lite chooses the largest value in a neighbourhood. Convert only
        // this private view. The game's depth plane is also used for FG.
        if (layout.w & 1u) {
            depth=1.f-clamp(as_type<float>(bits),0.f,1.f);
        } else {
            const uint d=bits & 0xffffffu;
            depth=float((layout.w & 2u) ? d : 0xffffffu-d)/16777215.f;
        }
    }
    z.write(float4(depth),p);
}
)MSL";
#endif

struct CubeLibrary {
    NSString *root;
    NSDictionary *manifest;
    Pipelines pipes;
    Pipeline depth,rcas,opaque;

    static Pipeline pipeline(NSString *source, NSString *name) {
        MTLCompileOptions *opts=[MTLCompileOptions new];
        opts.languageVersion=MTLLanguageVersion3_1;
        opts.mathMode=MTLMathModeSafe;
        NSError *err=nil;
        auto lib=[device newLibraryWithSource:source options:opts error:&err];
        check(lib!=nil,err.localizedDescription);
        auto fn=[lib newFunctionWithName:name];
        check(fn!=nil,@"missing Cube kernel");
        Pipeline p=[device newComputePipelineStateWithFunction:fn error:&err];
        check(p && p.maxTotalThreadsPerThreadgroup>=64,err.localizedDescription);
        return p;
    }

    explicit CubeLibrary(NSString *folder):root(folder) {
        NSData *bytes=readFile(root,@"matrix/graph.json",@CUBE_GRAPH_SHA);
        manifest=[NSJSONSerialization JSONObjectWithData:bytes options:0 error:nil];
        check([manifest[@"lowering"] isEqual:@"matrix"] &&
              [manifest[@"stages"] isEqual:@[@"pass1",@"pass2",@"pass3",@"post"]] &&
              [manifest[@"networks"][@"lite"][@"id"] isEqual:@"FSR4L-i8"],@"incomplete matrix graph");
        pipes=compile(device,[root stringByAppendingPathComponent:@"matrix"],manifest[@"modules"]);
#ifndef WF_FSR412_INLINE_DEPTH
        depth=pipeline([NSString stringWithUTF8String:depthSource],@"prepareDepth");
#endif
        NSData *msl=readFile(root,@"cube/rcas.metal",@CUBE_RCAS_SHA);
        rcas=pipeline([[NSString alloc] initWithData:msl encoding:NSUTF8StringEncoding],@"fsr_rcas_pass");
        // With RCAS disabled the model already emits linear HDR, with B in alpha.
        // Preserve the RGB half values and make the result opaque for the game.
        opaque=pipeline([NSString stringWithUTF8String:R"MSL(
#include <metal_stdlib>
using namespace metal;
kernel void opaqueOutput(texture2d<half, access::read> src [[texture(1)]],
                         texture2d<half, access::write> dst [[texture(2)]],
                         uint2 p [[thread_position_in_grid]]) {
    dst.write(half4(src.read(p).rgb, half(1)), p);
}
)MSL"],@"opaqueOutput");
    }
};

struct CubeContext {
    id<MTLCommandQueue> queue;
    std::shared_ptr<CubeLibrary> lib;
    std::unique_ptr<Encoder> graph;
    unsigned maxW,maxH;
    unsigned frames=0;
    uint64_t owned=0;
    float previous=1.f;
    bool persistent=false;
    Buffer pinned[5]{};
    Buffer mappedBuffer(unsigned index,uint64_t address,uint64_t size) {
        if (!persistent) return alias(address,size,index==4);
        auto& b=pinned[index];
        if (!b) b=alias(address,size,index==4);
        need(uintptr_t(b.contents)==address && b.length==size,"Lite mapping changed");
        return b;
    }

    explicit CubeContext(FullMetalArgs *a):maxW(a->maxWidth),maxH(a->maxHeight) {
        need(wfLite::bounds(maxW,maxH),"Lite output exceeds the SDK tensor bucket");
        need(!getenv("METAL_FSR4_NEURAL_HEIGHT"),"full-size Cube assets required");
#ifdef WF_FSR412_EMBEDDED_ASSETS
        NSString *folder=@"";
#else
        const char *path=getenv("METAL_FSR4_ASSET_ROOT");
        need(path && *path=='/',"full-size Cube assets required");
        NSString *folder=[NSString stringWithUTF8String:path];
#endif
        device=MTLCreateSystemDefaultDevice();
        need(device!=nil,"Metal device");
        queue=[device newCommandQueue];
        need(queue!=nil,"Cube queue");
        // Contexts are recreated for every profile. Never reuse their history.
        static std::shared_ptr<CubeLibrary> cached;
        if (!cached || cached->rcas.device!=device || ![cached->root isEqual:folder])
            cached=std::make_shared<CubeLibrary>(folder);
        lib=cached;
        a->params.format[0]=wfLiteUnsharpened;
#ifdef WF_FSR412_PACKED_INPUT
        a->params.format[1]=wfLiteFloatColorDepth;
        if([lib->manifest[@"active_extents"] intValue]==1)a->params.format[2]=wfLite::capability;
#endif
        if (a->params.reserved==wfMapRequest) {
            persistent=true;
            a->params.reserved=wfMapAccepted;
        }
        a->liveBytes=0;
    }

    Texture image(MTLPixelFormat fmt,unsigned w,unsigned h,bool shared=false) {
        auto d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
        d.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
        d.storageMode=shared ? MTLStorageModeShared : MTLStorageModePrivate;
        auto t=[device newTextureWithDescriptor:d];
        need(t!=nil,"Lite texture");
        owned+=t.allocatedSize;
        return t;
    }

    static Texture view(Buffer b,MTLPixelFormat fmt,unsigned w,unsigned h,unsigned pitch,bool write) {
        auto d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:fmt width:w height:h mipmapped:NO];
        d.storageMode=MTLStorageModeShared;
        d.usage=write ? MTLTextureUsageShaderWrite : MTLTextureUsageShaderRead;
        Texture t=[b newTextureWithDescriptor:d offset:0 bytesPerRow:pitch];
        need(t!=nil,"linear texture view");
        return t;
    }

    void start(const Fsr4FrameParams& p) {
        unsigned rw=p.renderWidth, rh=p.renderHeight, W=p.width, H=p.height;
        graph=std::make_unique<Encoder>(device,[lib->root stringByAppendingPathComponent:@"matrix"],
                                        lib->manifest,lib->pipes,rw,rh,W,H);
        auto& g=*graph;
        owned=g.scratch.length+g.weights.length;
        g.history=image(rgba,W,H); g.reprojected=image(rgba,W,H); g.output=image(rgba,W,H);
        g.recurrent=image(MTLPixelFormatRGBA8Unorm,W,H);
        g.autoexp=image(MTLPixelFormatR32Float,2,1);
        g.exposure=image(MTLPixelFormatRG32Float,1,1,true);
        // The depth conversion texture follows the current input viewport. The
        // neural scratch, output and history follow the display resolution.
        need(owned<400ull*1024*1024,"Lite resource budget");
    }

    void execute(FullMetalArgs *a) {
#ifdef WF_FSR412_TRANSFER_STAMPS
        auto now=[](){return clock_gettime_nsec_np(CLOCK_UPTIME_RAW);};
        const auto entered=now();
#endif
        const auto& p=a->params;
        unsigned rw=p.renderWidth,rh=p.renderHeight,W=p.width,H=p.height;
        const bool dynamic=p.reserved&wfLite::dynamicBit;
        need(W<=maxW && H<=maxH && wfLite::frame(W,H,rw,rh,dynamic) &&
             a->frame==frames && (frames || p.reset==1) && p.reset<=1,"Lite frame contract");
        const bool packedColor=p.format[0]==26;
        [[maybe_unused]] const bool directDepth=p.format[1]!=44 && p.inverted;
#ifdef WF_FSR412_PACKED_INPUT
        need(wfLite::layout(p.format[0],p.format[1],p.format[2],p.format[3]),"unsupported Lite formats");
#else
        need(p.format[0]==10 && p.format[1]==cubeDepthFormat && p.format[2]==34 && p.format[3]==54,
             "unexpected Cube color, depth, motion or exposure format");
#endif
        const bool sharpen=p.reserved&1;
#ifdef WF_FSR412_INLINE_DEPTH
        need(p.inverted==1,"inline probe expects reversed depth");
#endif
        need(p.inverted<=1 && !p.jittered && p.reserved<=3 &&
             (sharpen ? p.padding>=.25f && p.padding<=1.f : p.padding==0.f) &&
             std::isfinite(p.exposure) && p.exposure>0 && std::isfinite(p.jx) && std::isfinite(p.jy) &&
             std::isfinite(p.mvx) && std::isfinite(p.mvy),"Lite constants");
        const unsigned bpp[]={packedColor?4u:8u,4,4,p.format[3]==54?2u:p.format[3]==41?4u:16u};
        Buffer buffers[4];
        for(unsigned i=0;i<4;i++) {
            unsigned w=i==3?1:rw,h=i==3?1:rh;
            need(p.pitch[i]%256==0 && p.pitch[i]>=w*bpp[i] && uint64_t(p.pitch[i])*h<=a->inputBytes[i] &&
                 a->input[i]!=a->output,"Lite input span");
            for(unsigned j=0;j<i;j++) need(a->input[i]!=a->input[j],"aliased input");
            buffers[i]=mappedBuffer(i,a->input[i],a->inputBytes[i]);
        }
        need(p.outputPitch%256==0 && p.outputPitch>=W*8 && uint64_t(p.outputPitch)*H<=a->outputBytes,
             "Lite output span");
        Buffer result=mappedBuffer(4,a->output,a->outputBytes);
        Texture dest=view(result,rgba,W,H,p.outputPitch,true);
        if (!graph || graph->W!=W || graph->H!=H || graph->ultra!=wfLite::ultra(W,rw)) {
            need(p.reset,"display or model change without reset");
            start(p);
        } else if (graph->c.renderW!=rw || graph->c.renderH!=rh) {
            need(dynamic || p.reset,"preset change without reset");
            graph->setRenderSize(rw,rh);
        }
        auto& g=*graph;
        auto& c=g.c;
        g.color=view(buffers[0],packedColor?MTLPixelFormatRG11B10Float:rgba,rw,rh,p.pitch[0],false);
        g.mv=view(buffers[2],MTLPixelFormatRG16Float,rw,rh,p.pitch[2],false);
#ifdef WF_FSR412_INLINE_DEPTH
        g.depth=view(buffers[1],MTLPixelFormatR32Float,rw,rh,p.pitch[1],false);
#else
        // D3D12 copies only the four-byte depth plane from D32S8.
        if (directDepth) g.depth=view(buffers[1],MTLPixelFormatR32Float,rw,rh,p.pitch[1],false);
        else if (!g.depth || g.depth.width<rw || g.depth.height<rh) {
            owned=g.scratch.length+g.weights.length+g.history.allocatedSize+g.reprojected.allocatedSize+
                  g.output.allocatedSize+g.recurrent.allocatedSize+g.autoexp.allocatedSize+g.exposure.allocatedSize;
            g.depth=image(MTLPixelFormatR32Float,dynamic?W:rw,dynamic?H:rh);
            need(owned<400ull*1024*1024,"Lite resource budget");
        }
#endif
#ifdef WF_FSR412_TRANSFER_STAMPS
        const auto ready=now();
#endif
        const float expValue=p.format[3]!=54 ? *static_cast<const float*>(buffers[3].contents)
            : float(*static_cast<const _Float16*>(buffers[3].contents));
        need(std::isfinite(expValue) && expValue>=0,"exposure input");
        float exposure[]={expValue,0};
        [g.exposure replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:exposure bytesPerRow:8];
        c.jitter[0]=p.jx; c.jitter[1]=p.jy;
        c.motionScale[0]=p.mvx; c.motionScale[1]=p.mvy;
        c.reset=p.reset; c.preExposure=p.exposure; c.prevExposure=p.reset?p.exposure:previous;
        c.rcas=unsigned(sharpen); c.sharpness=sharpen ? 1.f+std::log2(p.padding)*.5f : 0.f;
        auto cb=[queue commandBuffer];
        need(cb!=nil,"Lite command buffer");
        if (p.reset) {
            auto blit=[cb blitCommandEncoder];
            // Scratch is large enough for a zero plane before the first dispatch.
            [blit fillBuffer:g.scratch range:NSMakeRange(0,g.scratch.length) value:0];
            for(Texture t in @[g.history,g.recurrent,g.autoexp]) {
                NSUInteger pitch=(t.width*(t==g.history?8:4)+255)&~NSUInteger(255);
                [blit copyFromBuffer:g.scratch sourceOffset:0 sourceBytesPerRow:pitch sourceBytesPerImage:pitch*t.height
                   sourceSize:MTLSizeMake(t.width,t.height,1) toTexture:t destinationSlice:0 destinationLevel:0
                   destinationOrigin:MTLOriginMake(0,0,0)];
            }
            [blit endEncoding];
        }
#ifndef WF_FSR412_INLINE_DEPTH
        if (!directDepth) {
            auto depthEncoder=[cb computeCommandEncoder];
            need(depthEncoder!=nil,"depth encoder");
            unsigned layout[]={p.pitch[1]/4,rw,rh,unsigned(p.format[1]!=44) | (p.inverted<<1)};
            [depthEncoder setComputePipelineState:lib->depth];
            [depthEncoder setBuffer:buffers[1] offset:0 atIndex:0];
            [depthEncoder setBytes:layout length:sizeof(layout) atIndex:1];
            [depthEncoder setTexture:g.depth atIndex:0];
            [depthEncoder dispatchThreadgroups:MTLSizeMake((rw+8)/8,(rh+8)/8,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
            [depthEncoder endEncoding];
        }
#endif
        g.encode(cb,sharpen);
        auto enc=[cb computeCommandEncoder];
        need(enc!=nil,"Lite output encoder");
        [enc setTexture:g.output atIndex:1]; [enc setTexture:dest atIndex:2];
        if (sharpen) {
            // RCAS consumes the log-space output and converts to linear HDR.
            struct RCAS {float sharp; uint32_t unused[3]; float preExposure; uint32_t pad[3];};
            static_assert(sizeof(RCAS)==32);
            RCAS params={p.padding,{},p.exposure,{}};
            [enc setComputePipelineState:lib->rcas];
            [enc setBytes:&params length:sizeof(params) atIndex:0];
            [enc setTexture:g.exposure atIndex:0];
            [enc dispatchThreadgroups:MTLSizeMake((W+15)/16,(H+15)/16,1) threadsPerThreadgroup:MTLSizeMake(64,1,1)];
        } else {
            [enc setComputePipelineState:lib->opaque];
            [enc dispatchThreads:MTLSizeMake(W,H,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
        }
        [enc endEncoding];
        auto done=dispatch_semaphore_create(0);
        [cb addCompletedHandler:^(id<MTLCommandBuffer>){dispatch_semaphore_signal(done);}];
        a->pending=1;
#ifdef WF_FSR412_TRANSFER_STAMPS
        const auto submit=now();
#endif
        [cb commit];
        // While GPU work is pending the D3D12 buffers are still aliased.
        // On a slow frame drain the command buffer before falling back.
        const bool late=dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))!=0;
        if(late) [cb waitUntilCompleted];
        a->pending=0;
        g.color=nil; g.mv=nil;
#ifdef WF_FSR412_INLINE_DEPTH
        g.depth=nil;
#else
        if (directDepth) g.depth=nil;
#endif
        need(!late,"Lite GPU timeout");
        need(cb.status==MTLCommandBufferStatusCompleted && cb.GPUEndTime>cb.GPUStartTime &&
             cb.GPUStartTime>0,"Lite GPU completion or timestamps");
        a->gpuMs=(cb.GPUEndTime-cb.GPUStartTime)*1000;
#ifdef WF_FSR412_MOTION_PROBE
        if (directDepth && frames%120<12)
            sampleMotion(p,frames+1,buffers[1].contents,buffers[2].contents);
#endif
#ifdef WF_FSR412_TRANSFER_STAMPS
        printf("TRANSFER_METAL seq=%u alias_ns=%llu encode_ns=%llu submit_ns=%llu complete_ns=%llu start_ns=%llu end_ns=%llu\n",
               frames+1,ready-entered,submit-ready,submit,now(),
               (unsigned long long)(cb.GPUStartTime*1e9),(unsigned long long)(cb.GPUEndTime*1e9));
#endif
        a->liveBytes=owned;
        a->validated=1;
#ifdef WF_FSR412_INLINE_DEPTH
        if (!frames || p.reset || (frames+1)%60==0)
            fprintf(stderr,"FSR412_INLINE_DEPTH consumed frame=%u format=%u\n",frames+1,p.format[1]);
#endif
#ifdef WF_FSR412_KCD
        // Steam can discard Windows stdout. This is emitted by the native
        // command buffer owner only after successful Metal completion.
        if (frames<2 || p.reset || (frames+1)%60==0)
            fprintf(stderr,"KCD_LITE pid=%d model=FSR4L-i8 version=4.1.2 graph=%s frame=%u "
                "render=%ux%u display=%ux%u passes=10 rcas=%.4f mv=%.4f,%.4f exposure=%.5f "
                "reset=%u gpu_ms=%.6f sharpen=%u\n",int(getpid()),CUBE_GRAPH_SHA,frames+1,rw,rh,W,H,
                c.sharpness,p.mvx,p.mvy,expValue,p.reset,a->gpuMs,c.rcas);
#else
        if (!frames || p.reset) printf("CUBE_LITE model=FSR4L-i8 version=4.1.2 graph=%s render=%ux%u display=%ux%u "
            "passes=10 depth=24 rcas=%.4f mv=%.4f,%.4f exposure=%.4f alpha=1 reset=%u\n",
            CUBE_GRAPH_SHA,rw,rh,W,H,c.sharpness,p.mvx,p.mvy,expValue,p.reset);
#endif
        previous=p.exposure;
        ++frames;
    }
};
}
using FullMetalContext=fsr412::CubeContext;
