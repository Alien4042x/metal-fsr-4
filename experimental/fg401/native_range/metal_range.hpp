#pragma once
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cstdio>
#include <cstdlib>

using Pipeline = id<MTLComputePipelineState>;
using Buffer = id<MTLBuffer>;
constexpr NSUInteger bytes = 232915648;

static void need(bool ok, const char* message) {
    if (!ok) {
        fprintf(stderr, "RANGE FAIL %s\n", message);
        exit(1);
    }
}

static Pipeline compile(id<MTLDevice> dev, NSString* dir, unsigned i) {
    NSString* path = [dir stringByAppendingPathComponent:[NSString stringWithFormat:@"%u.metal", i]];
    NSString* source = [NSString stringWithContentsOfFile:path encoding:NSUTF8StringEncoding error:nil];
    need(source != nil, "missing kernel");
    NSError* error = nil;
    id<MTLLibrary> library = [dev newLibraryWithSource:source options:nil error:&error];
    if (!library) fprintf(stderr, "%.1800s\n", error.localizedDescription.UTF8String);
    need(library != nil, "compile Metal");
    NSString* name = [NSString stringWithFormat:@"fg401_pass%u_native", i];
    id<MTLFunction> function = [library newFunctionWithName:name];
    need(function != nil, "kernel name");
    Pipeline p = [dev newComputePipelineStateWithFunction:function error:&error];
    if (!p) fprintf(stderr, "%.1800s\n", error.localizedDescription.UTF8String);
    need(p && p.threadExecutionWidth == 32 && p.maxTotalThreadsPerThreadgroup >= 32, "pipeline width");
    return p;
}

static void encode(id<MTLCommandBuffer> cb, Pipeline const (&pipelines)[9], unsigned count,
                   Buffer scratch, Buffer weights, Buffer const (&constants)[9]) {
    id<MTLComputeCommandEncoder> e = [cb computeCommandEncoder];
    need(cb && e, "command buffer");
    [e setBuffer:scratch offset:0 atIndex:0];
    [e setBuffer:weights offset:0 atIndex:1];
    for (unsigned j = 0; j < count; ++j) {
        [e setComputePipelineState:pipelines[j]];
        [e setBuffer:constants[j] offset:0 atIndex:2];
        const MTLSize grid = (j%2) ? MTLSizeMake(112,1,1) : MTLSizeMake(14,90,1);
        [e dispatchThreadgroups:grid threadsPerThreadgroup:MTLSizeMake(32,1,1)];
        if (j+1 < count) [e memoryBarrierWithScope:MTLBarrierScopeBuffers];
    }
    [e endEncoding];
}
