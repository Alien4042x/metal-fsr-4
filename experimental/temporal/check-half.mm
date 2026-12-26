// Run the real temporal shader's FP16 conversion without loading any weights.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <vector>

static float expand(uint16_t bits) {
    _Float16 value;
    std::memcpy(&value, &bits, sizeof(value));
    return float(value);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 2) {
            std::fprintf(stderr, "usage: check-half fsr4_metal_temporal.metal\n");
            return 2;
        }
        std::vector<float> input;
        std::vector<uint32_t> expected;
        auto pair = [&](float magnitude, uint32_t bits) {
            input.push_back(magnitude);
            input.push_back(-magnitude);
            expected.push_back(bits);
            expected.push_back(bits | 0x8000u);
        };
        // Include both signs of every finite half, every midpoint and its
        // float neighbors. At a tie, only the low bit decides the result.
        for (uint32_t i = 0; i < 0x7c00u; ++i) {
            float x = expand(i);
            float mid = i == 0x7bffu ? 65520.f : (x + expand(i + 1)) * .5f;
            pair(x, i);
            pair(std::nextafter(mid, -INFINITY), i);
            pair(mid, i + (i & 1u));
            pair(std::nextafter(mid, INFINITY), i + 1);
        }
        for (uint32_t bits : {0x00000001u, 0x007fffffu, 0x00800000u, 0x7f7fffffu,
                              0x7f800000u, 0x7fc00000u, 0x7fa31111u, 0x7fffffffu}) {
            float v;
            std::memcpy(&v, &bits, sizeof(v));
            pair(v, bits > 0x7f800000u ? 0x7e00u : bits >= 0x7f7fffffu ? 0x7c00u : 0u);
        }

        NSError *error = nil;
        NSString *source = [NSString stringWithContentsOfFile:@(argv[1])
                                                   encoding:NSUTF8StringEncoding error:&error];
        if (!source) {
            NSLog(@"%@", error);
            return 2;
        }
        source = [source stringByAppendingString:
            @"\nkernel void round_half(constant FrameParams& frame [[buffer(0)]],"
             "device const float* values [[buffer(1)]], device uint* outputBits [[buffer(2)]],"
             "uint id [[thread_position_in_grid]]) {"
             "  Temporal t{frame}; outputBits[id] = t.halfRNE(values[id]);"
             "}\n"];
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) {
            std::fprintf(stderr, "No Metal device\n");
            return 2;
        }
        auto options = [MTLCompileOptions new];
        options.languageVersion = MTLLanguageVersion2_3;
        options.mathMode = MTLMathModeSafe;
        options.mathFloatingPointFunctions = MTLMathFloatingPointFunctionsPrecise;
        auto lib = [device newLibraryWithSource:source options:options error:&error];
        auto kernel = [lib newFunctionWithName:@"round_half"];
        auto pipeline = kernel ? [device newComputePipelineStateWithFunction:kernel error:&error] : nil;
        if (!pipeline) {
            NSLog(@"%@", error);
            return 2;
        }
        auto src = [device newBufferWithBytes:input.data() length:input.size() * sizeof(float)
                                      options:MTLResourceStorageModeShared];
        auto dst = [device newBufferWithLength:input.size() * sizeof(uint32_t)
                                       options:MTLResourceStorageModeShared];
        auto queue = [device newCommandQueue];
        auto command = [queue commandBuffer];
        auto encoder = [command computeCommandEncoder];
        if (!src || !dst || !encoder) return 2;
        std::memset(dst.contents, 0xff, dst.length);
        uint32_t frame[25] = {};
        [encoder setComputePipelineState:pipeline];
        [encoder setBytes:frame length:sizeof(frame) atIndex:0];
        [encoder setBuffer:src offset:0 atIndex:1];
        [encoder setBuffer:dst offset:0 atIndex:2];
        [encoder dispatchThreads:MTLSizeMake(input.size(), 1, 1)
           threadsPerThreadgroup:MTLSizeMake(pipeline.threadExecutionWidth, 1, 1)];
        [encoder endEncoding];
        [command commit];
        [command waitUntilCompleted];
        if (command.status != MTLCommandBufferStatusCompleted) {
            NSLog(@"%@", command.error);
            return 2;
        }
        const auto *actual = static_cast<const uint32_t *>(dst.contents);
        for (size_t i = 0; i < input.size(); ++i) {
            if (actual[i] != expected[i]) {
                std::fprintf(stderr, "%a expected %04x got %04x\n", input[i], expected[i], actual[i]);
                return 1;
            }
        }
        std::printf("PASS %zu binary16 conversions on %s\n", input.size(), device.name.UTF8String);
        return 0;
    }
}
