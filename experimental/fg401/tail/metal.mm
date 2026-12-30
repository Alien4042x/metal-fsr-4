// Native arm64 Unix library called by the isolated FG401 cube.
#include "abi.hpp"
#include <Metal/Metal.h>
#include <Foundation/Foundation.h>
#include <dlfcn.h>
#include <memory>
#include <stdexcept>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <chrono>
#include <string>
#include <unistd.h>
#ifdef WF_FG_PACKED_ASSETS
#include <cstdlib>
#include <mach-o/getsect.h>
#endif

namespace {
using namespace tail401;
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
__attribute__((used,section("__DATA_CONST,__fg_abi")))
const uint32_t packedAbi[] = {bridgeVersion,sizeof(Args)};
#endif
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
[[maybe_unused]] constexpr bool compactPass(unsigned p) {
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
#ifdef WF_FG402_CUBE_COST
#include "../../fg402/network_cost.hpp"
#endif
#ifdef WF_FG_PACKED_ASSETS
const uint8_t* assetSection(const char* section, unsigned long& size) {
    Dl_info info{};
    require(dladdr(reinterpret_cast<const void*>(&assetSection), &info) && info.dli_fbase,
            "FG library location");
    const auto* data = getsectiondata(static_cast<const mach_header_64*>(info.dli_fbase),
                                      "__DATA_CONST", section, &size);
    require(data && size, "missing embedded FG shader section");
    return data;
}

NSDictionary* metalAssets() {
    unsigned long size = 0;
    const auto* bytes = assetSection("__fg_metal", size);
    auto data = [NSData dataWithBytesNoCopy:const_cast<uint8_t*>(bytes) length:size freeWhenDone:NO];
    id assets = [NSPropertyListSerialization propertyListWithData:data options:NSPropertyListImmutable
                                                           format:nil error:nil];
    require([assets isKindOfClass:NSDictionary.class] && [assets count] == passes(Fast),
            "invalid embedded Metal shaders");
    return assets;
}

NSString* archiveFolder() {
    const auto* path = std::getenv("METAL_FG_CACHE_DIR");
    auto folder = path ? [NSString stringWithUTF8String:path] :
        [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Caches/Metal FSR 4/fg-4.0.2"];
    if (![folder isAbsolutePath]) return nil;
    return [[NSFileManager defaultManager] createDirectoryAtPath:folder withIntermediateDirectories:YES
                                                      attributes:nil error:nil] ? folder : nil;
}
#endif
struct Graph {
#ifdef WF_FG402_CUBE_COST
    NetworkCost cost;
    unsigned restored=0;
#endif
#ifdef TAIL_CUBE_COUNTERS
    PassCounters counter;
#endif
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [dev newCommandQueue];
    Pipeline pso[last+1]{};
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
    Schedule schedule{};
#endif
    Buffer scratch, weights, constants, source, decoded;
    unsigned next = 0, mode, expected;
    explicit Graph([[maybe_unused]] NSString* folder,unsigned m) : mode(m),expected(early(m)?beginEarly(m):start(m)) {
        require(mode>Control && mode<Modes && dev && queue, "Metal device or mode");
#ifdef WF_FG_PACKED_ASSETS
        require(m == Fast, "embedded shaders require fast mode");
        auto assets = metalAssets();
#endif
#ifdef WF_FG402_CUBE_COST
        cost.init(dev);
#endif
#ifdef TAIL_CUBE_COUNTERS
        counter.init(dev);
#endif
#ifdef TAIL_GAME_CACHE
        require(m==Fast,"game archive requires fast mode");
        const auto started=Timer::now();
#ifdef WF_FG_PACKED_ASSETS
        GameArchive cache(dev,archiveFolder());
#else
        GameArchive cache(dev,folder);
#endif
#endif
        for (unsigned index=expected;index<=last;++index) @autoreleasepool {
            if (index>endEarly(mode) && index<start(mode)) continue;
#ifdef WF_FG_PACKED_ASSETS
            id data=assets[[NSString stringWithFormat:@"%u",index]];
            require([data isKindOfClass:NSData.class], "missing embedded Metal shader");
            auto source=[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
#else
            NSString* sub=index<57 ? @"../stem/loops" : index<91 ? @"../front/loops" : index<=106 ? @"../early/loops" :
                index<=earlyLast ? @"../middle/loops" :
                (index==154 && mode==Fused ? @"resident" : @"loops");
            if (matrix(mode) && !noWeights(index) && !prefetch(index)) sub=tiled(mode) && index>=first ? @"tiles" : @"matrix";
            if (stem(mode) && compactPass(index)) sub=@"compact";
            if (mode==Fast && (index==156 || index==166 || index==176 || index==186 || index==188))
                sub=@"fast";
            NSString* path=[folder stringByAppendingPathComponent:[NSString stringWithFormat:@"%@/%u.metal",sub,index]];
            NSString* source=[NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
#endif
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
    unsigned encode(id<MTLCommandBuffer> cb, Buffer working, unsigned firstPass, unsigned end, bool sampling) {
        unsigned count=0;
        id<MTLComputeCommandEncoder> encoder=nil;
        for (unsigned j=firstPass;j<=end;++j) {
            if(j==firstPass || sampling) {
#ifdef TAIL_CUBE_COUNTERS
                if(sampling)encoder=counter.encoder(cb,j-firstPass);
                else
#endif
                encoder=[cb computeCommandEncoder];
                require(encoder!=nil,"compute encoder");
                [encoder setBuffer:working offset:0 atIndex:0];
                [encoder setBuffer:weights offset:0 atIndex:1];
                if (decoded) [encoder setBuffer:decoded offset:0 atIndex:3];
            }
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
            const Grid shape=schedule.groups[j];
#else
            const Grid shape=grid(j);
#endif
            [encoder setComputePipelineState:pso[j]];
            [encoder setBuffer:constants offset:constantSize*(j-firstPass) atIndex:2];
            [encoder dispatchThreadgroups:MTLSizeMake(shape.x,shape.y,shape.z)
                    threadsPerThreadgroup:(j==18?MTLSizeMake(8,8,1):MTLSizeMake(32,1,waves(j)))];
            if (j==end || sampling) [encoder endEncoding];
            else [encoder memoryBarrierWithScope:MTLBarrierScopeBuffers];
            ++count;
        }
        return count;
    }
#ifdef WF_FG402_PREPARE_NEXT
    // Fast uses one persistent shared UAV. Bind resources and record only,
    // leaving the contents and the actual submission behind the producer fence.
    id<MTLCommandBuffer> prepared=nil;
    unsigned preparedFirst=0, preparedCount=0;
    void prepareNext(bool prefix) {
        const unsigned begin=prefix?start(mode):beginEarly(mode);
        const unsigned end=prefix?last:endEarly(mode);
        auto cb=[queue commandBuffer];
        require(cb!=nil,"next Metal buffer");
#ifdef WF_FG402_CUBE_COST
        const unsigned stage=prefix?1:0;
        restored=0;
        if(cost.restoring(stage,next+(prefix?0:1)))
            preparedCount=restored=cost.restore(cb,scratch,stage,end+1-begin);
        else
#endif
        preparedCount=encode(cb,scratch,begin,end,false);
        preparedFirst=begin;
        prepared=cb;
    }
#endif
    void run(Args& a) {
#ifdef WF_FG402_CUBE_COST
        const auto startCost=Timer::now();
        const unsigned activeRestore=restored;
#endif
        const bool prefix=expected<=earlyLast;
        const unsigned end=prefix?endEarly(mode):last;
        require(a.mode==mode && a.frame==next && a.firstPass==expected && a.src && a.dst &&
                a.constants && a.size==(prefix?earlyBytes(mode):transfer),"frame contract");
#if defined(WF_FG_PACKED_ASSETS) && defined(WF_FG402_CUBE)
        if (!next && prefix) {
            require(a.schedule.valid(),"invalid 4K dispatch schedule");
            schedule=a.schedule;
            const auto earlyGrid=schedule.groups[2], lateGrid=schedule.groups[154];
            fprintf(stderr,"FG402_GRIDS early=%ux%u late=%ux%u passes=%u\n",
                    earlyGrid.x,earlyGrid.y,lateGrid.x,lateGrid.y,passes(mode));
        } else {
            require(!std::memcmp(&a.schedule,&schedule,sizeof(schedule)),"changed FG schedule");
        }
#endif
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
#ifdef WF_FG402_CUBE_COST
            fprintf(cost.events,"CUBE_PINNED zero_weights=2304\n");
#else
            fprintf(stderr,"CUBE_PINNED zero_weights=2304\n");
#endif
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
#ifdef FG402_SNAPSHOT
        // Dedicated Cube replay build only. Capture the full shared UAV
        // after the input fence, and again before signaling the output.
        auto snapshot=[&](const char* name,const void* ptr,size_t bytes) {
            if(a.frame!=10)return;
            require(inPlace(mode) && a.src==a.dst,"snapshot mapping");
            auto path=std::string(FG402_SNAPSHOT)+(prefix?"/early-":"/late-")+name+".bin";
            auto f=fopen(path.c_str(),"wbx");
            require(f!=nullptr,"snapshot create");
            auto n=fwrite(ptr,1,bytes,f);
            require(fclose(f)==0 && n==bytes,"snapshot write");
        };
        snapshot("in",reinterpret_cast<const void*>(a.src),scratchSize);
        snapshot("constants",constants.contents,(end+1-expected)*constantSize);
        snapshot("weights",weights.contents,weightsSize);
#endif
#ifdef WF_FG402_PREPARE_NEXT
        id<MTLCommandBuffer> cb=prepared ? prepared : [queue commandBuffer];
#else
        auto cb=[queue commandBuffer];
#endif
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
#ifdef WF_FG402_PREPARE_NEXT
        require(mode==Fast && inPlace(mode) && !sampling,"requires shared fast path");
        if(prepared) {
            require(preparedFirst==expected && preparedCount==end+1-expected,"prepared range");
            a.dispatched=preparedCount;
            prepared=nil;
#ifdef WF_FG402_CUBE_COST
            if(a.frame==1)fprintf(cost.events,"FG402_PREPARED first=%u count=%u frame=1\n",expected,preparedCount);
#else
            if(a.frame==1)fprintf(stderr,"FG402_PREPARED first=%u count=%u frame=1\n",expected,preparedCount);
#endif
        } else {
            require(!a.frame && prefix,"missing prepared Metal buffer");
            a.dispatched=encode(cb,working,expected,end,false);
        }
        [cb commit];
        try {
            prepareNext(prefix);
        } catch(...) {
            // The worker may release the D3D12 gate on error. Retire the
            // submitted Metal segment first so the UAV is safe to reuse.
            [cb waitUntilCompleted];
            throw;
        }
#else
        a.dispatched=encode(cb,working,expected,end,sampling);
        [cb commit];
#endif
        [cb waitUntilCompleted];
        if (cb.error) fprintf(stderr,"%.1200s\n",cb.error.localizedDescription.UTF8String);
        require(cb.status==MTLCommandBufferStatusCompleted && !cb.error,"Metal completion");
#ifdef FG402_SNAPSHOT
        snapshot("out",working.contents,scratchSize);
#endif
#ifdef TAIL_CUBE_COUNTERS
        if(sampling)counter.report(a.frame,expected,end+1-expected);
#endif
        a.gpuMs=(cb.GPUEndTime-cb.GPUStartTime)*1000;
        require(cb.GPUStartTime>0 && a.gpuMs>0 && std::isfinite(a.gpuMs),"Metal interval");
#ifdef WF_FG402_CUBE_COST
        cost.record(a,prefix?0:1,working,activeRestore,
                    std::chrono::duration<double,std::milli>(Timer::now()-startCost).count());
#endif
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
            if (!p || p->version!=tail401::bridgeVersion || p->length!=sizeof(Args)) return 1;
            p->completed=p->dispatched=0;
            p->gpuMs=p->copyInMs=p->copyOutMs=0;
#ifdef WF_FG_PACKED_ASSETS
            if (p->op == readDxilAssets) {
                unsigned long size = 0;
                const auto* data = assetSection("__fg_dxil", size);
                p->src = reinterpret_cast<uintptr_t>(data);
                p->size = size;
                p->completed = 1;
                return 0;
            }
#endif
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
