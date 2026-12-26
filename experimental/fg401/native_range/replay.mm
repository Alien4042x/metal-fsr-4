// Each measured command buffer contains the entire serial 168..176 graph fragment.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>

using Clock = std::chrono::steady_clock;
#include "metal_range.hpp"

static NSData* load(NSString* dir, NSString* name, NSUInteger length) {
    NSData* input = [NSData dataWithContentsOfFile:[dir stringByAppendingPathComponent:name]
                                         options:NSDataReadingMappedIfSafe error:nil];
    if (!input || input.length != length) fprintf(stderr, "Invalid %s\n", name.UTF8String);
    need(input && input.length == length, "capture size");
    return input;
}

struct Replay {
    id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [dev newCommandQueue];
    Pipeline pso[2][9]{};
    Buffer scratch, weights, constants[9]{};
    NSData *before, *pre176, *after;

    void setup(NSString* root) {
        need(dev && queue, "Metal device");
        printf("RANGE DEVICE %s\n", dev.name.UTF8String);
        for (unsigned v = 0; v < 2; v++) {
            NSString* dir = [root stringByAppendingPathComponent:v ? @"loops" : @"base"];
            for (unsigned j = 0; j < 9; ++j) @autoreleasepool {
                // Both variants use identical padding programs.
                pso[v][j] = (v && j % 2) ? pso[0][j] : compile(dev, dir, j+168);
                printf("RANGE PSO %c %u width=%lu\n", 'A'+v, j+168,
                       (unsigned long)pso[v][j].threadExecutionWidth);
            }
        }
    }

    Buffer input(NSString* dir, NSString* name, NSUInteger size) {
        NSData* data = load(dir, name, size);
        Buffer b = [dev newBufferWithBytes:data.bytes length:size options:MTLResourceStorageModeShared];
        need(b != nil, "Metal input allocation");
        return b;
    }

    void bind(NSString* dir) {
        before = load(dir, @"u0-before.bin", bytes);
        pre176 = load(dir, @"u0-pre176.bin", bytes);
        after = load(dir, @"u0-after.bin", bytes);
        need(memcmp(before.bytes, pre176.bytes, bytes) && memcmp(pre176.bytes, after.bytes, bytes),
             "inactive input");
        scratch = [dev newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        need(scratch != nil, "scratch allocation");
        weights = input(dir, @"t0.bin", 10657152);
        for (unsigned j = 0; j < 9; ++j) {
            NSString* name = [NSString stringWithFormat:@"b1-%u.bin", j+168];
            constants[j] = input(dir, name, 1472);
        }
    }

    void run(unsigned v, unsigned count, int sample) {
        memcpy(scratch.contents, before.bytes, bytes);
        id<MTLCommandBuffer> cb = [queue commandBuffer];
        encode(cb, pso[v], count, scratch, weights, constants);
        const auto start = Clock::now();
        [cb commit];
        [cb waitUntilCompleted];
        const double wall = std::chrono::duration<double, std::milli>(Clock::now()-start).count();
        if (cb.error) fprintf(stderr, "%.1200s\n", cb.error.localizedDescription.UTF8String);
        need(cb.status == MTLCommandBufferStatusCompleted && !cb.error, "command completion");
        const auto expected = static_cast<const unsigned char*>((count == 8 ? pre176 : after).bytes);
        const auto actual = static_cast<const unsigned char*>(scratch.contents);
        if (memcmp(expected, actual, bytes)) {
            size_t diff=0, first=bytes;
            for (size_t i=0; i<bytes; ++i) if (expected[i] != actual[i]) {
                if (!diff) first=i;
                ++diff;
            }
            fprintf(stderr, "RANGE FAIL %c count=%u sample=%d diff=%zu first=%zu expected=%u actual=%u\n",
                    'A'+v, count, sample, diff, first, expected[first], actual[first]);
            exit(1);
        }
        if (count == 8) {
            printf("RANGE CHECK %c pre176=0\n", 'A'+v);
            return;
        }
        const double ms = (cb.GPUEndTime - cb.GPUStartTime)*1000.0;
        need(cb.GPUStartTime > 0 && std::isfinite(ms) && ms>0 && wall>0, "timestamp");
        printf("RANGE SAMPLE %d %c warm=%u gpu_ms=%.9f wall_ms=%.9f different=0\n",
               sample, 'A'+v, unsigned(sample < 8), ms, wall);
    }
};

int main(int argc, const char** argv) {
    @autoreleasepool {
        setbuf(stdout, nullptr);
        need(argc == 2 || argc == 3, "usage: replay KERNEL_DIR [CAPTURE_DIR]");
        Replay r;
        r.setup([NSString stringWithUTF8String:argv[1]]);
        if (argc == 2) return 0;
        r.bind([NSString stringWithUTF8String:argv[2]]);
        for (unsigned v=0; v<2; ++v) @autoreleasepool { r.run(v, 8, -1); }
        for (int i=0; i<56; ++i) @autoreleasepool {
            r.run("ABBABAAB"[i%8] == 'B', 9, i);
        }
        puts("RANGE PASS first=168 last=176 verified=56 timed=48");
        return 0;
    }
}
