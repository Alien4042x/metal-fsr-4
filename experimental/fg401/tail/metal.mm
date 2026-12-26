// Native arm64 Unix library called by the isolated FG401 cube.
#include "abi.hpp"
#include <Metal/Metal.h>
#include <Foundation/Foundation.h>
#include <dlfcn.h>
#include <memory>
#include <stdexcept>
#include <cmath>
#include <cstdio>
#include <chrono>
#include <string>
#include <unistd.h>

namespace {
using namespace tail401;
using Buffer = id<MTLBuffer>;
using Pipeline = id<MTLComputePipelineState>;
using Timer = std::chrono::steady_clock;
void require(bool ok,const char* msg) {
    if (!ok) throw std::runtime_error(msg);
}
double copyTimed(void* dst,const void* src,size_t size) {
    const auto t=Timer::now();
    memcpy(dst,src,size);
    return std::chrono::duration<double,std::milli>(Timer::now()-t).count();
}
constexpr bool compactPass(unsigned p) {
    return p==2 || p==4 || p==6 || p==10 || p==12 || p==14 ||
           p==57 || p==59 || p==86 || p==88 || p==119 ||
           (p>=121 && p<=142 && (p-121)%3==0) ||
           (p%2==0 && ((p>=92 && p<=106) || (p>=158 && p<=164) ||
                       (p>=168 && p<=174) || (p>=178 && p<=184)));
}
#ifdef TAIL_GAME_CACHE
#include "../game/archive.hpp"
#endif
#ifdef TAIL_CUBE_COUNTERS
#include "../game/perf/counters.hpp"
#endif
struct Graph {
#ifdef TAIL_CUBE_COUNTERS
    PassCounters counter;
#endif
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [dev newCommandQueue];
    Pipeline pso[last+1]{};
    Buffer scratch, weights, constants, source, decoded;
    unsigned next = 0, mode, expected;
    explicit Graph(NSString* folder,unsigned m) : mode(m),expected(early(m)?beginEarly(m):start(m)) {
        require(mode>Control && mode<Modes && dev && queue, "Metal device or mode");
#ifdef TAIL_CUBE_COUNTERS
        counter.init(dev);
#endif
#ifdef TAIL_GAME_CACHE
        require(m==Fast,"game archive requires fast mode");
        const auto started=Timer::now();
        GameArchive cache(dev,folder);
#endif
        for (unsigned index=expected;index<=last;++index) @autoreleasepool {
            if (index>endEarly(mode) && index<start(mode)) continue;
            NSString* sub=index<57 ? @"../stem/loops" : index<91 ? @"../front/loops" : index<=106 ? @"../early/loops" :
                index<=earlyLast ? @"../middle/loops" :
                (index==154 && mode==Fused ? @"resident" : @"loops");
            if (matrix(mode) && !noWeights(index) && !prefetch(index)) sub=tiled(mode) && index>=first ? @"tiles" : @"matrix";
            if (stem(mode) && compactPass(index)) sub=@"compact";
            if (mode==Fast && (index==156 || index==166 || index==176 || index==186 || index==188))
                sub=@"fast";
            NSString* path=[folder stringByAppendingPathComponent:[NSString stringWithFormat:@"%@/%u.metal",sub,index]];
            NSString* source=[NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
            require(source!=nil,"missing source");
            NSError* error=nil;
            // The final reduction across the two SIMD groups adds three
            // FP32 terms. Reassociation changes FP16 rounding in PSOs 63..77.
            MTLCompileOptions* options=nil;
            if (waves(index)>1) {
                options=[MTLCompileOptions new];
                options.mathMode=MTLMathModeSafe;
            }
            auto library=[dev newLibraryWithSource:source options:options error:&error];
            if (!library) fprintf(stderr,"PSO %u %.1200s\n",index,error.localizedDescription.UTF8String);
            require(library!=nil,"shader compilation");
            auto fn=[library newFunctionWithName:[NSString stringWithFormat:@"fg401_pass%u_native",index]];
            require(fn!=nil,"no function");
#ifdef TAIL_GAME_CACHE
            pso[index]=cache.load(fn,&error);
#else
            pso[index]=[dev newComputePipelineStateWithFunction:fn error:&error];
#endif
            require(pso[index] && pso[index].threadExecutionWidth==32 &&
                    pso[index].maxTotalThreadsPerThreadgroup>=(index==18?64:32*waves(index)),"pipeline width");
            printf("TAIL_PIPELINE pso=%u width=32\n",index);
            fflush(stdout);
        }
#ifdef TAIL_GAME_CACHE
        cache.save();
        fprintf(stderr,"FG401_ARCHIVE ready_ms=%.3f\n",std::chrono::duration<double,std::milli>(Timer::now()-started).count());
#endif
        if (!mapped(mode)) {
            scratch=[dev newBufferWithLength:scratchSize options:MTLResourceStorageModeShared];
            require(scratch!=nil,"scratch allocation");
            memset(scratch.contents,0xa5,scratchSize);
        }
        constants=[dev newBufferWithLength:earlyCount*constantSize options:MTLResourceStorageModeShared];
        require(constants!=nil,"constants allocation");
    }
    Buffer wrap(uint64_t address,NSUInteger bytes) {
        const auto page=getpagesize();
        if (address%page || bytes%page)
            fprintf(stderr,"TAIL_ALIGNMENT offset=%llu page=%d\n",(unsigned long long)(address%page),page);
        require(!(address%page) && !(bytes%page),"unaligned D3D12 mapping");
        Buffer b=[dev newBufferWithBytesNoCopy:(void*)address length:bytes
                            options:MTLResourceStorageModeShared deallocator:nil];
        require(b && b.contents==(void*)address && b.length>=bytes,"Metal mapping failed");
        return b;
    }
    void run(Args& a) {
        const bool prefix=expected<=earlyLast;
        const unsigned end=prefix?endEarly(mode):last;
        require(a.mode==mode && a.frame==next && a.firstPass==expected && a.src && a.dst &&
                a.constants && a.size==(prefix?earlyBytes(mode):transfer),"frame contract");
        if (!weights) {
            require(a.weights,"missing initial weights");
#ifdef TAIL_CUBE_PINNED
            // PSO 154. The second half of the 32-channel filter is padded
            // with eight zero columns for each of the 32 output channels.
            auto w=reinterpret_cast<const uint16_t*>(a.weights+10354560);
            for(unsigned plane=0;plane<2;++plane)
                for(unsigned row=0;row<9*16;++row)
                    for(unsigned k=8;k<16;++k)
                        require(w[plane*4608+2304+16*row+k]==0,"154 padding changed");
            fprintf(stderr,"CUBE_PINNED zero_weights=2304\n");
#endif
            weights=[dev newBufferWithBytes:(const void*)a.weights length:weightsSize options:MTLResourceStorageModeShared];
        }
        require(weights!=nil,"weights allocation");
        if (matrix(mode) && !decoded) {
            // Fixed E4M3 bytes used by weight loads, cached once with t0.
            // Keep the original buffer for bias, FP16 and mixed-format reads.
            decoded=[dev newBufferWithLength:weightsSize*2 options:MTLResourceStorageModeShared];
            require(decoded!=nil,"decoded weights allocation");
            _Float16 values[256];
            for (unsigned i=0;i<256;++i) {
                unsigned e=(i>>3)&15, m=i&7;
                float x=e?std::ldexp(float(8+m),int(e)-10):float(m)/512.0f;
                values[i]=(i&127)==127?NAN:(i&128?-x:x);
            }
            auto bytes=static_cast<const uint8_t*>(weights.contents);
            auto out=static_cast<_Float16*>(decoded.contents);
            for (unsigned i=0;i<weightsSize;++i) out[i]=values[bytes[i]];
        }
        memcpy(constants.contents,(const void*)a.constants,(end+1-expected)*constantSize);
        auto cb=[queue commandBuffer];
        require(cb!=nil,"command buffer");
        // Both Map ranges remain alive until completion. Keep the full backing
        // extent, including when a shorter window is copied to/from D3D12.
        Buffer working=scratch;
        if (inPlace(mode)) {
            require(a.src==a.dst,"separate shared buffers");
            if (!scratch) scratch=wrap(a.dst,backing);
            require(scratch.contents==(void*)a.dst,"changed shared UAV");
            working=scratch;
        } else if (mapped(mode)) {
            if (!source) {
                source=wrap(a.src,transfer);
                scratch=wrap(a.dst,backing);
            }
            require(source.contents==(void*)a.src && scratch.contents==(void*)a.dst,"changed D3D12 mapping");
            working=scratch;
            auto copy=[cb blitCommandEncoder];
            require(copy!=nil,"copy encoder");
            [copy copyFromBuffer:source sourceOffset:0 toBuffer:working destinationOffset:0 size:a.size];
            [copy endEncoding];
        } else a.copyInMs=copyTimed(scratch.contents,(const void*)a.src,a.size);
#ifdef TAIL_CUBE_COUNTERS
        const bool sampling=a.frame%4==2;
#else
        constexpr bool sampling=false;
#endif
        id<MTLComputeCommandEncoder> encoder=nil;
        for (unsigned j=expected;j<=end;++j) {
            if(j==expected || sampling) {
#ifdef TAIL_CUBE_COUNTERS
                if(sampling)encoder=counter.encoder(cb,j-expected);
                else
#endif
                encoder=[cb computeCommandEncoder];
                require(encoder!=nil,"compute encoder");
                [encoder setBuffer:working offset:0 atIndex:0];
                [encoder setBuffer:weights offset:0 atIndex:1];
                if (decoded) [encoder setBuffer:decoded offset:0 atIndex:3];
            }
            Grid shape=grid(j);
            [encoder setComputePipelineState:pso[j]];
            [encoder setBuffer:constants offset:constantSize*(j-expected) atIndex:2];
            [encoder dispatchThreadgroups:MTLSizeMake(shape.x,shape.y,shape.z)
                    threadsPerThreadgroup:(j==18?MTLSizeMake(8,8,1):MTLSizeMake(32,1,waves(j)))];
            if (j==end || sampling) [encoder endEncoding];
            else [encoder memoryBarrierWithScope:MTLBarrierScopeBuffers];
            ++a.dispatched;
        }
        [cb commit];
        [cb waitUntilCompleted];
        if (cb.error) fprintf(stderr,"%.1200s\n",cb.error.localizedDescription.UTF8String);
        require(cb.status==MTLCommandBufferStatusCompleted && !cb.error,"Metal completion");
#ifdef TAIL_CUBE_COUNTERS
        if(sampling)counter.report(a.frame,expected,end+1-expected);
#endif
        a.gpuMs=(cb.GPUEndTime-cb.GPUStartTime)*1000;
        require(cb.GPUStartTime>0 && a.gpuMs>0 && std::isfinite(a.gpuMs),"Metal interval");
        if (!mapped(mode)) a.copyOutMs=copyTimed((void*)a.dst,scratch.contents,a.size);
        if (!prefix) ++next;
        expected=(!prefix && early(mode))?beginEarly(mode):start(mode);
    }
};
#ifndef TAIL_PREFLIGHT
std::unique_ptr<Graph> live;
int32_t invoke(void* pointer) {
    @autoreleasepool {
        try {
            auto* p=static_cast<Args*>(pointer);
            if (!p || p->version!=2 || p->length!=sizeof(Args)) return 1;
            p->completed=p->dispatched=0;
            p->gpuMs=p->copyInMs=p->copyOutMs=0;
            if (p->op==0 && !live) {
                Dl_info info{};
                require(dladdr((const void*)&invoke,&info) && info.dli_fname,"library location");
                auto path=[[NSString stringWithUTF8String:info.dli_fname] stringByDeletingLastPathComponent];
                live=std::make_unique<Graph>(path,p->mode);
            } else if (p->op==1 && live) {
                live->run(*p);
            } else if (p->op==2 && live) {
                live.reset();
            } else return 2;
            p->completed=1;
            return 0;
        } catch(const std::exception& e) {
            fprintf(stderr,"FAIL TAIL_METAL %s\n",e.what());
            return 3;
        }
    }
}
#endif
}
#ifdef TAIL_PREFLIGHT
int main(int argc,char** argv) {
    if (argc!=2 && argc!=3) return 1;
    @autoreleasepool {
        Graph g([[NSString stringWithUTF8String:argv[1]] stringByDeletingLastPathComponent],argc==3?unsigned(atoi(argv[2])):unsigned(Wide));
        printf("TAIL_READY device=%s pipelines=%u\n",g.dev.name.UTF8String,passes(g.mode));
    }
}
#else
extern "C" {__attribute__((visibility("default"))) int32_t (*__wine_unix_call_funcs[])(void*)={invoke};}
#endif
