// Exercise the four inference kernels with synthetic weights, including
// partial SIMD tiles. Check both raw dot products and quantized outputs.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

struct Kernel {
    NSString *name;
    unsigned inputChannels, outputChannels;
    bool upscale;
};

static void require(bool ok, const char *why) {
    if (!ok) {
        std::fprintf(stderr, "FAIL %s\n", why);
        std::exit(1);
    }
}

static void check(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLComputePipelineState> pipeline,
                  Kernel kernel, unsigned w, unsigned h, bool extremes) {
    const auto [name, ic, oc, up] = kernel;
    const unsigned shape[] = {up ? w : w * 2, up ? h : h * 2};
    const unsigned k = up ? ic : 4 * ic;
    const unsigned pixels = w * h, outputSize = pixels * oc * (up ? 4 : 1);
    auto buffer = [&](size_t bytes) {
        auto result = [device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        require(result != nil, "buffer allocation");
        return result;
    };
    auto input = buffer(shape[0] * shape[1] * ic);
    auto skip = buffer(outputSize);
    auto weights = buffer(4 * oc * ic);
    auto bias = buffer(oc * sizeof(float));
    auto scales = buffer(5 * sizeof(float));
    auto sums = buffer(outputSize * sizeof(int32_t));
    auto output = buffer(outputSize);
    uint32_t seed = 123;
    for (id<MTLBuffer> data : {input, skip, weights}) {
        for (size_t i = 0; i < data.length; ++i) {
            seed = 1664525u * seed + 1013904223u;
            static_cast<int8_t *>(data.contents)[i] = extremes ? -128 : int(seed >> 24) - 128;
        }
    }
    const auto x = static_cast<const int8_t *>(input.contents);
    const auto filter = static_cast<const int8_t *>(weights.contents);
    const auto residual = static_cast<const int8_t *>(skip.contents);
    auto b = static_cast<float *>(bias.contents);
    auto s = static_cast<float *>(scales.contents);
    for (unsigned c = 0; c < oc; ++c) b[c] = (int(c % 9) - 4) * .5f;
    s[0] = s[1] = 1.f / 128.f;
    s[2] = .25f; s[3] = .5f; s[4] = 1.f;
    std::fill_n(static_cast<int32_t *>(sums.contents), outputSize, INT32_MIN);
    auto cmd = [queue commandBuffer];
    auto encoder = [cmd computeCommandEncoder];
    require(encoder != nil, "command encoder");
    [encoder setComputePipelineState:pipeline];
    unsigned index = 0;
    [encoder setBuffer:input offset:0 atIndex:index++];
    if (up) [encoder setBuffer:skip offset:0 atIndex:index++];
    for (id<MTLBuffer> data : {weights, bias, scales, sums, output})
        [encoder setBuffer:data offset:0 atIndex:index++];
    [encoder setBytes:shape length:sizeof(shape) atIndex:index];
    [encoder dispatchThreadgroups:MTLSizeMake((pixels + 7) / 8, oc / 8, up ? 4 : 1)
            threadsPerThreadgroup:MTLSizeMake(32, 1, 1)];
    [encoder endEncoding];
    [cmd commit];
    [cmd waitUntilCompleted];
    require(cmd.status == MTLCommandBufferStatusCompleted, "Metal execution");

    for (unsigned i = 0; i < outputSize; ++i) {
        const unsigned c = i % oc;
        const unsigned col = (i / oc) % (up ? 2 * w : w);
        const unsigned row = (i / oc) / (up ? 2 * w : w);
        const unsigned plane = up ? 2 * (row % 2) + col % 2 : 0;
        int sum = 0;
        for (unsigned j = 0; j < k; ++j) {
            const unsigned sx = up ? col / 2 : 2 * col + (j / ic) % 2;
            const unsigned sy = up ? row / 2 : 2 * row + (j / ic) / 2;
            sum += x[(sy * shape[0] + sx) * ic + j % ic] * filter[(plane * oc + c) * k + j];
        }
        float value = sum * s[1] * s[0] + b[c];
        if (up) value += residual[i] * s[2];
        value /= up ? s[3 + c / 16] : s[2 + c / (oc / 2)];
        const int expected = std::clamp(int(std::nearbyint(value)), -128, 127);
        if (static_cast<const int32_t *>(sums.contents)[i] != sum ||
            static_cast<const int8_t *>(output.contents)[i] != expected) {
            std::fprintf(stderr, "FAIL %s %ux%u output %u extremes=%d\n", name.UTF8String, w, h, i, extremes);
            std::exit(1);
        }
    }
}

int main(int argc, char **argv) {
    @autoreleasepool {
        require(argc == 2, "expected path to wine_temporal_batch_convolutions.metal");
        auto device = MTLCreateSystemDefaultDevice();
        auto queue = [device newCommandQueue];
        require(queue != nil, "Metal device and queue");
        NSError *err = nil;
        auto source = [NSString stringWithContentsOfFile:@(argv[1]) encoding:NSUTF8StringEncoding error:&err];
        require(source != nil, "shader source");
        auto options = [MTLCompileOptions new];
        options.languageVersion = MTLLanguageVersion2_3;
        options.mathMode = MTLMathModeSafe;
        options.mathFloatingPointFunctions = MTLMathFloatingPointFunctionsPrecise;
        auto lib = [device newLibraryWithSource:source options:options error:&err];
        if (!lib) NSLog(@"%@", err);
        require(lib != nil, "shader compilation");
        auto constants = [MTLFunctionConstantValues new];
        bool trace = true;
        [constants setConstantValue:&trace type:MTLDataTypeBool atIndex:1];
        const Kernel kernels[] = {{@"pass3402", 16, 32, false}, {@"pass6402", 32, 64, false},
                                  {@"ct9402", 64, 32, true}, {@"ct11402", 32, 16, true}};
        for (const auto &kernel : kernels) {
            auto f = [lib newFunctionWithName:kernel.name constantValues:constants error:&err];
            require(f != nil, "kernel specialization");
            auto pipeline = [device newComputePipelineStateWithFunction:f error:&err];
            require(pipeline && pipeline.threadExecutionWidth == 32, "32-lane pipeline");
            for (bool extremes : {false, true}) {
                check(device, queue, pipeline, kernel, 1, 1, extremes);
                check(device, queue, pipeline, kernel, 5, 3, extremes);
                check(device, queue, pipeline, kernel, 8, 4, extremes);
            }
            std::printf("PASS %s\n", kernel.name.UTF8String);
        }
    }
}
