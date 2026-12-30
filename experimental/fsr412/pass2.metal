// 2160 Lite pass2. Input and output have two planes of 16 signed channels
// with one padding pixel on each edge. All address indices below count pairs.
#include <metal_stdlib>
#include <metal_simdgroup_matrix>
using namespace metal;
struct TensorSizes { uint4 tensorSizes[9]; };

// WEIGHTS
#if WINOGRAD
@WINOGRAD@
#endif

inline simdgroup_half8x8 halfFragment(half2 v) {
    simdgroup_half8x8 m;
    m.thread_elements()[0] = v.x;
    m.thread_elements()[1] = v.y;
    return m;
}

inline simdgroup_float8x8 biasFragment(int2 v) {
    simdgroup_float8x8 m;
    m.thread_elements()[0] = float(v.x);
    m.thread_elements()[1] = float(v.y);
    return m;
}

inline float2 sums(simdgroup_float8x8 m) {
    return float2(m.thread_elements()[0], m.thread_elements()[1]);
}

// Signed int8 operands are exact in half. The largest dot has 144 products,
// so the sum including any of the Lite biases fits in 24 significant bits.
// rint(x/256) is the original (x + 127 + ((x >> 8) & 1)) >> 8.
inline simdgroup_half8x8 quantize(simdgroup_float8x8 m, float lower) {
    return halfFragment(half2(clamp(rint(sums(m) * (1.f/256.f)), lower, 127.f)));
}

kernel void fsr4_model_v07_fp8_no_scale_pass2(device char2* ScratchBuffer [[buffer(0)]], device const int2* InitializerBuffer [[buffer(1)]], constant TensorSizes& CsTensorSizes [[buffer(2)]], uint2 group [[threadgroup_position_in_grid]], uint simd [[simdgroup_index_in_threadgroup]], uint lane [[thread_index_in_simdgroup]]) {
#if WINOGRAD
    // Two 16x2 strips. The border pass clears any inactive row in the final pair.
#else
    // Two 32-lane SIMD groups process 32 pixels each in a single row.
#endif
    // Fragment layout as in ../mlx-fragment-store/block.metal (Apple Inc.
    // 2024, MIT, see ../mlx-fragment-store/LICENSE-MLX.txt).
    const uint row = ((lane >> 2) & 4) + ((lane >> 1) & 3);
    const uint pair = ((lane >> 2) & 2) + (lane & 1);
#if WINOGRAD
    const uint x = group.x * 32 + simd * 16 + row * 2;
    const uint y = group.y * 2;
    const uint2 size = CsTensorSizes.tensorSizes[4].xy;
    constexpr uint stride = 15392 / 2, plane = 8342464 / 2;
    const uint pixel = (y + 1) * stride + (x + 1) * 8 + pair;
    device const char2* input = ScratchBuffer + 66547328 / 2 + pixel;
    WinogradQuad quad = winograd16<7696, false, false>(input - stride - 8, spatialW, x, y, lane);
#else
    const uint x0 = group.x * 64 + simd * 32;
    const uint2 size = CsTensorSizes.tensorSizes[4].xy;
    if (x0 >= size.x || group.y >= size.y) return;
    const uint x = x0 + row * 4;
    constexpr uint stride = 15392 / 2, plane = 8342464 / 2;
    const uint pixel = (group.y + 1) * stride + (x + 1) * 8 + pair;
    device const char2* input = ScratchBuffer + 66547328 / 2 + pixel;

    // Each lane has four adjacent pixels and two channels per 8-wide block.
    simdgroup_float8x8 spatial[4][2];
    #pragma clang loop unroll(full)
    for (uint n = 0; n < 2; ++n) {
        auto b = biasFragment(InitializerBuffer[9344 / 8 + n * 4 + pair]);
        #pragma clang loop unroll(full)
        for (uint p = 0; p < 4; ++p) spatial[p][n] = b;
    }
    #pragma clang loop unroll(full)
    for (uint tap = 0; tap < 9; ++tap) {
        #pragma clang loop unroll(full)
        for (uint k = 0; k < 2; ++k) {
            const uint w = (tap * 4 + k * 2) * 32 + lane;
            auto w0 = halfFragment(spatialW[w]);
            auto w1 = halfFragment(spatialW[w + 32]);
            device const char2* src = input - stride - 8 + (tap / 3) * stride + (tap % 3) * 8 + k * 4;
            #pragma clang loop unroll(full)
            for (uint p = 0; p < 4; ++p) {
                auto a = halfFragment(half2(src[p * 8]));
                simdgroup_multiply_accumulate(spatial[p][0], a, w0, spatial[p][0]);
                simdgroup_multiply_accumulate(spatial[p][1], a, w1, spatial[p][1]);
            }
        }
    }

#endif
    simdgroup_half8x8 mixed[4][4];
    simdgroup_float8x8 proj[4][4];
    #pragma clang loop unroll(full)
    for (uint p = 0; p < 4; ++p) {
        #pragma clang loop unroll(full)
        for (uint k = 0; k < 2; ++k) {
#if WINOGRAD
            const float2 bias = float2(InitializerBuffer[9344 / 8 + k * 4 + pair]);
            mixed[p][k] = halfFragment(half2(clamp(rint((quad.spatial[p][k] + bias) / 256.f), -128.f, 127.f)));
            mixed[p][2 + k] = halfFragment(half2(input[plane + (p / 2) * stride + (p % 2) * 8 + k * 4]));
#else
            mixed[p][k] = quantize(spatial[p][k], -128.f);
            mixed[p][2 + k] = halfFragment(half2(input[plane + p * 8 + k * 4]));
#endif
        }
        #pragma clang loop unroll(full)
        for (uint n = 0; n < 4; ++n)
            proj[p][n] = biasFragment(InitializerBuffer[13824 / 8 + n * 4 + pair]);
    }

    // Feed eight expanded channels at a time straight into the projection.
    #pragma clang loop unroll(full)
    for (uint e = 0; e < 8; ++e) {
        simdgroup_float8x8 acc[4];
        auto b = biasFragment(InitializerBuffer[11520 / 8 + e * 4 + pair]);
        #pragma clang loop unroll(full)
        for (uint p = 0; p < 4; ++p) acc[p] = b;
        #pragma clang loop unroll(full)
        for (uint k = 0; k < 4; ++k) {
            auto w = halfFragment(expandW[(k * 8 + e) * 32 + lane]);
            #pragma clang loop unroll(full)
            for (uint p = 0; p < 4; ++p)
                simdgroup_multiply_accumulate(acc[p], mixed[p][k], w, acc[p]);
        }
        #pragma clang loop unroll(full)
        for (uint p = 0; p < 4; ++p) {
            auto a = quantize(acc[p], 0.f);
            #pragma clang loop unroll(full)
            for (uint n = 0; n < 4; ++n) {
                auto w = halfFragment(projectW[(e * 4 + n) * 32 + lane]);
                simdgroup_multiply_accumulate(proj[p][n], a, w, proj[p][n]);
            }
        }
    }

    // Keep all lanes participating through the last matrix operation.
    #pragma clang loop unroll(full)
    for (uint p = 0; p < 4; ++p) {
#if WINOGRAD
        if (x + (p % 2) >= size.x) continue;
#else
        if (x + p >= size.x) continue;
#endif
        #pragma clang loop unroll(full)
        for (uint n = 0; n < 4; ++n) {
#if WINOGRAD
            const uint offset = (n / 2) * plane + (p / 2) * stride + (p % 2) * 8 + (n % 2) * 4;
#else
            const uint offset = (n / 2) * plane + p * 8 + (n % 2) * 4;
#endif
            const float scale = n < 2 ? (1.f/64.f) : (1.f/128.f);
            float2 result = float2(input[offset]) * .5f + sums(proj[p][n]) * scale;
            ScratchBuffer[pixel + offset] = char2(clamp(rint(result), -128.f, 127.f));
        }
    }
}
