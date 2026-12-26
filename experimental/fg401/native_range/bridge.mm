#include "bridge_abi.hpp"
#include "metal_range.hpp"
#include <dlfcn.h>
#include <cmath>
#include <cstring>
#include <memory>

namespace {
struct MetalRange {
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [dev newCommandQueue];
    Pipeline pso[9]{};
    Buffer scratch, weights, constants[9]{};

    MetalRange(NSString* dir, const RangeArgs& args) {
        need(dev && queue, "Metal device");
        weights = [dev newBufferWithBytes:(const void*)args.weights length:10657152
                                  options:MTLResourceStorageModeShared];
        scratch = [dev newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        need(weights && scratch, "Metal buffer allocation");
        // Poison unused space. Never seed this allocation from reference outputs.
        memset(scratch.contents, 0xa5, bytes);
        for (unsigned j=0; j<9; ++j) @autoreleasepool {
            constants[j] = [dev newBufferWithLength:1472 options:MTLResourceStorageModeShared];
            need(constants[j] != nil, "constant buffer");
            pso[j] = compile(dev, dir, 168+j);
        }
        printf("HYBRID METAL device=%s pipelines=9 transfer=%llu\n", dev.name.UTF8String, rangeTransfer);
        fflush(stdout);
    }

    void execute(RangeArgs& args) {
        for (unsigned j=0; j<9; ++j)
            memcpy(constants[j].contents, (const void*)(args.constants + j*1472), 1472);
        memcpy(scratch.contents, (const void*)args.src, args.transfer);
        id<MTLCommandBuffer> cb = [queue commandBuffer];
        encode(cb, pso, args.passes, scratch, weights, constants);
        [cb commit];
        [cb waitUntilCompleted];
        need(cb.status == MTLCommandBufferStatusCompleted && !cb.error, "hybrid GPU completion");
        args.gpuMs = (cb.GPUEndTime - cb.GPUStartTime)*1000.0;
        need(cb.GPUStartTime > 0 && args.gpuMs > 0 && std::isfinite(args.gpuMs), "Metal GPU time");
        memcpy((void*)args.dst, scratch.contents, args.transfer);
    }
};
static std::unique_ptr<MetalRange> context;

int32_t invoke(void* pointer) {
    @autoreleasepool {
        auto* a = static_cast<RangeArgs*>(pointer);
        if (!a || a->version != 1 || a->length != sizeof(*a) || a->transfer != rangeTransfer) return 1;
        a->completed = 0;
        if (a->op == 0 && !context && a->weights) {
            Dl_info info{};
            if (!dladdr((const void*)&invoke, &info) || !info.dli_fname) return 2;
            NSString* folder = [[NSString stringWithUTF8String:info.dli_fname] stringByDeletingLastPathComponent];
            context = std::make_unique<MetalRange>([folder stringByAppendingPathComponent:@"loops"], *a);
        } else if (a->op == 1 && context && a->src && a->dst && a->constants &&
                   (a->passes == 8 || a->passes == 9)) {
            context->execute(*a);
        } else if (a->op == 2 && context) {
            context.reset();
        } else return 3;
        a->completed = 1;
        return 0;
    }
}
}
extern "C" {
__attribute__((visibility("default"))) int32_t (*__wine_unix_call_funcs[])(void*)={invoke};
}
