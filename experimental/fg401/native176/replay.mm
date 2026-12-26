// Isolated pass 176 replay. Each GPU interval contains just one dispatch.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

static void require(bool ok, const char* message) {
    if (!ok) {
        fprintf(stderr, "FAIL %s\n", message);
        exit(1);
    }
}

static NSData* load(NSString* folder, NSString* name) {
    NSData* input = [NSData dataWithContentsOfFile:[folder stringByAppendingPathComponent:name]
                                         options:NSDataReadingMappedIfSafe error:nil];
    if (!input || input.length == 0) {
        fprintf(stderr, "Missing input %s\n", name.UTF8String);
        exit(1);
    }
    return input;
}

static id<MTLComputePipelineState> compile(id<MTLDevice> device, NSString* sourceDir, NSString* variant) {
    NSString* source = [[NSString alloc] initWithData:load(sourceDir, [variant stringByAppendingString:@".metal"])
                                            encoding:NSUTF8StringEncoding];
    require(source != nil, "invalid Metal source");
    NSError* error = nil;
    id<MTLLibrary> library = [device newLibraryWithSource:source options:nil error:&error];
    if (!library) fprintf(stderr, "%.1200s\n", error.localizedDescription.UTF8String);
    require(library != nil, "Metal compilation");
    id<MTLFunction> function = [library newFunctionWithName:@"fg401_pass176_native"];
    require(function != nil, "missing pass 176 kernel");
    id<MTLComputePipelineState> pso = [device newComputePipelineStateWithFunction:function error:&error];
    if (!pso) fprintf(stderr, "%.1200s\n", error.localizedDescription.UTF8String);
    require(pso && pso.threadExecutionWidth == 32 && pso.maxTotalThreadsPerThreadgroup >= 32, "pipeline contract");
    printf("COMPILED %s width=%lu shared=%lu\n", variant.UTF8String,
           (unsigned long)pso.threadExecutionWidth, (unsigned long)pso.staticThreadgroupMemoryLength);
    return pso;
}

static size_t differences(const void* lhs, const void* rhs, size_t count) {
    const auto a = static_cast<const unsigned char*>(lhs), b = static_cast<const unsigned char*>(rhs);
    size_t n = 0;
    for (size_t i=0; i<count; ++i) n += (a[i]!=b[i]);
    return n;
}

int main(int argc, const char** argv) {
    @autoreleasepool {
        setbuf(stdout, nullptr);
        require(argc==2 || argc==3, "usage: replay KERNEL_DIR [CAPTURE_DIR]");
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        require(dev != nil, "no Metal device");
        printf("DEVICE %s\n", dev.name.UTF8String);
        NSString* root = [NSString stringWithUTF8String:argv[1]];
        id<MTLComputePipelineState> pipelines[] = {compile(dev,root,@"reference"), compile(dev,root,@"resident")};
        if (argc==2) return 0;
        NSString* data = [NSString stringWithUTF8String:argv[2]];
        NSData* before = load(data, @"u0-before.bin");
        NSData* after = load(data, @"u0-after.bin");
        NSData* weights = load(data, @"t0.bin");
        NSData* constants = load(data, @"b1.bin");
        require(before.length==after.length && before.length==232915648 &&
                weights.length==10657152 && constants.length==1472, "input sizes");
        const auto shape = static_cast<const uint32_t*>(constants.bytes)+84*4;
        require(shape[0]==430 && shape[1]==180, "tensor grid mismatch");
        size_t changed = differences(before.bytes, after.bytes, before.length);
        require(changed>0, "inactive capture");
        printf("INPUT scratch=%lu weights=%lu constants=%lu changed=%zu\n", (unsigned long)before.length,
               (unsigned long)weights.length, (unsigned long)constants.length, changed);
        id<MTLCommandQueue> queue = [dev newCommandQueue];
        id<MTLBuffer> scratch = [dev newBufferWithLength:before.length options:MTLResourceStorageModeShared];
        id<MTLBuffer> initializer = [dev newBufferWithBytes:weights.bytes length:weights.length options:MTLResourceStorageModeShared];
        id<MTLBuffer> cb = [dev newBufferWithBytes:constants.bytes length:constants.length options:MTLResourceStorageModeShared];
        require(queue && scratch && initializer && cb, "Metal allocations");
        NSData* nativeReference = nil;
        const char schedule[] = "ABBABAAB";
        constexpr unsigned warm=8, samples=48;
        for (unsigned i=0; i<warm+samples; ++i) @autoreleasepool {
            const char version=schedule[i%8];
            // Restore inputs and validate outside the measured GPU command buffer.
            memcpy(scratch.contents, before.bytes, before.length);
            id<MTLCommandBuffer> command = [queue commandBuffer];
            id<MTLComputeCommandEncoder> encoder = [command computeCommandEncoder];
            require(command && encoder, "command buffer");
            [encoder setComputePipelineState:pipelines[version=='B']];
            [encoder setBuffer:scratch offset:0 atIndex:0];
            [encoder setBuffer:initializer offset:0 atIndex:1];
            [encoder setBuffer:cb offset:0 atIndex:2];
            [encoder dispatchThreadgroups:MTLSizeMake(14,90,1) threadsPerThreadgroup:MTLSizeMake(32,1,1)];
            [encoder endEncoding];
            [command commit];
            [command waitUntilCompleted];
            if (command.error) fprintf(stderr,"%.1200s\n",command.error.localizedDescription.UTF8String);
            require(command.status==MTLCommandBufferStatusCompleted && !command.error, "command completion");
            if (i==0) nativeReference=[NSData dataWithBytes:scratch.contents length:before.length];
            const bool amdMatch=memcmp(after.bytes, scratch.contents, after.length)==0;
            const bool refMatch=memcmp(nativeReference.bytes, scratch.contents, before.length)==0;
            if (i<2 || !amdMatch || !refMatch)
                printf("CHECK %c different_amd=%zu different_native=%zu\n",version,
                       differences(scratch.contents, after.bytes, after.length),
                       differences(scratch.contents, nativeReference.bytes, before.length));
            if (i>=1) require(amdMatch && refMatch, "output mismatch, rejecting timings");
            double ms=(command.GPUEndTime-command.GPUStartTime)*1000.0;
            require(std::isfinite(ms) && command.GPUStartTime>0 && ms>0 && ms<10000, "GPU timestamp");
            printf("SAMPLE %u %c warm=%u gpu_ms=%.9f\n",i,version,unsigned(i<warm),ms);
        }
        printf("PASS pass=176 comparisons=%u timed=%u\n",warm+samples,samples);
    }
    return 0;
}
