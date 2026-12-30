// Template specialized by pass1.py for 54 x 180 groups of 64 x 2 threads.
#include <metal_stdlib>
#include <metal_simdgroup_matrix>
using namespace metal;
using H = simdgroup_half8x8;
using F = simdgroup_float8x8;

#if WINOGRAD
@WINOGRAD@
#endif
constant half2 filters[@DENSE16@ * 32] = {
@WEIGHTS@
};

inline H pairH(half2 v) {
    H m;
    m.thread_elements()[0] = v.x;
    m.thread_elements()[1] = v.y;
    return m;
}

inline F biasF(int2 v) {
    F m;
    m.thread_elements()[0] = float(v.x);
    m.thread_elements()[1] = float(v.y);
    return m;
}

inline float2 readF(thread const F& m) {
    return float2(m.thread_elements()[0], m.thread_elements()[1]);
}

inline half2 requantize(float2 values) {
    return half2(clamp(rint(values), -128.0f, 127.0f));
}

kernel void fsr4_model_v07_fp8_no_scale_pass1(device char2* ScratchBuffer [[buffer(0)]], constant int2* InitializerBuffer [[buffer(1)]],
#if WINOGRAD
    constant uint4* extents [[buffer(2)]],
#endif
    uint2 group [[threadgroup_position_in_grid]], uint lane [[thread_index_in_simdgroup]],
    uint sg [[simdgroup_index_in_threadgroup]]) {
    // M4 Pro coordinates as in experimental/mlx-fragment-store/block.metal.
    // Adapted from MLX BaseMMAFrag<T,8,8>::get_coord. Copyright © 2024 Apple Inc.
    // MIT license, see experimental/mlx-fragment-store/LICENSE-MLX.txt.
    const uint row = ((lane >> 1) & 3) + ((lane >> 4) * 4);
    const uint col = 2 * (lane & 1) + 4 * ((lane >> 3) & 1);
    const uint x = group.x * 32 + (sg & 1) * 16 + row * 2;
    const uint y = group.y * 4 + (sg >> 1) * 2;
    const uint origin = y * 30752 + x * 16 + col;
    constant int2* bias = InitializerBuffer + col / 2;

#if WINOGRAD
    WinogradQuad quad = winograd16<15376, true, true>(ScratchBuffer + origin / 2, filters, x, y, lane, extents[0].xy);
    thread auto& center = quad.center;
#else
    // Fused signed dot products. Even 144 * 128 * 128 plus the largest
    // supplied bias is below 2^24. All products and partial sums are exact.
    // A matrix row represents a 2 x 2 quad, with p selecting a child pixel.
    F sums[4][2];
    half2 center[4][2];
    #pragma unroll
    for (uint p = 0; p < 4; ++p) {
        sums[p][0] = biasF(bias[3456 / 8]);
        sums[p][1] = biasF(bias[3456 / 8 + 4]);
    }
    #pragma unroll
    for (uint k = 0; k < 2; ++k) {
        half2 halo[4][4];
        #pragma unroll
        for (uint j = 0; j < 4; ++j) {
            #pragma unroll
            for (uint i = 0; i < 4; ++i) {
                // Scratch has one padding texel on the left and top. The
                // final halo tap is (1728,720), inside the 1920 x 1080 cap.
                const uint addr = origin + j * 30752 + i * 16 + k * 8;
                halo[j][i] = (x + i == 0 || y + j == 0) ? half2(0) : half2(ScratchBuffer[addr / 2]);
            }
        }
        #pragma unroll
        for (uint p = 0; p < 4; ++p)
            center[p][k] = halo[1 + (p >> 1)][1 + (p & 1)];
        #pragma unroll
        for (uint t = 0; t < 9; ++t) {
            const uint base = (4 * t + k * 2) * 32 + lane;
            H w0 = pairH(filters[base]), w1 = pairH(filters[base + 32]);
            #pragma unroll
            for (uint p = 0; p < 4; ++p) {
                H a = pairH(halo[t / 3 + (p >> 1)][t % 3 + (p & 1)]);
                simdgroup_multiply_accumulate(sums[p][0], a, w0, sums[p][0]);
                simdgroup_multiply_accumulate(sums[p][1], a, w1, sums[p][1]);
            }
        }
    }

#endif
    // The pinned integer shifts use round-to-nearest-even, including negatives.
    H result[4][2];
    #pragma unroll
    for (uint p = 0; p < 4; ++p) {
#if WINOGRAD
        H q0 = pairH(requantize((quad.spatial[p][0] + float2(bias[3456 / 8])) * @SPATIAL@f));
        H q1 = pairH(requantize((quad.spatial[p][1] + float2(bias[3456 / 8 + 4])) * @SPATIAL@f));
#else
        H q0 = pairH(requantize(readF(sums[p][0]) * @SPATIAL@f));
        H q1 = pairH(requantize(readF(sums[p][1]) * @SPATIAL@f));
#endif
        F r0 = biasF(bias[4736 / 8]), r1 = biasF(bias[4736 / 8 + 4]);
        #pragma unroll
        for (uint k = 0; k < 4; ++k) {
            F e = biasF(bias[4096 / 8 + k * 4]);
            H a = pairH(filters[(@DENSE0@ + k) * 32 + lane]);
            H b = pairH(filters[(@DENSE4@ + k) * 32 + lane]);
            simdgroup_multiply_accumulate(e, q0, a, e);
            simdgroup_multiply_accumulate(e, q1, b, e);
            H activation = pairH(requantize(max(readF(e), 0.0f) * @EXPAND@f));
            H c = pairH(filters[(@DENSE8@ + k * 2) * 32 + lane]);
            H d = pairH(filters[(@DENSE9@ + k * 2) * 32 + lane]);
            simdgroup_multiply_accumulate(r0, activation, c, r0);
            simdgroup_multiply_accumulate(r1, activation, d, r1);
        }
        const uint dst = origin + 33273664 + (1 + (p >> 1)) * 30752 + (1 + (p & 1)) * 16;
        half2 v0 = requantize(float2(center[p][0]) * 0.5f + readF(r0) * 0.015625f);
        half2 v1 = requantize(float2(center[p][1]) * 0.5f + readF(r1) * 0.015625f);
        ScratchBuffer[dst / 2] = char2(v0);
        ScratchBuffer[dst / 2 + 4] = char2(v1);
        result[p][0] = pairH(v0);
        result[p][1] = pairH(v1);
    }

    // The final 2 x 2 filter stays dynamic, like all four sets of biases.
    constant char* weights = reinterpret_cast<constant char*>(InitializerBuffer) + 4864 + col * 16 + row;
    const uint low = 66547328 + (y / 2 + 1) * 15392 + (x / 2 + 1) * 16 + col;
    #pragma unroll
    for (uint n = 0; n < 4; ++n) {
        F s = biasF(bias[6912 / 8 + n * 4]);
        #pragma unroll
        for (uint p = 0; p < 4; ++p) {
            #pragma unroll
            for (uint k = 0; k < 2; ++k) {
                const uint offset = p * 512 + n * 128 + k * 8;
                H w = pairH(half2(weights[offset], weights[offset + 16]));
                simdgroup_multiply_accumulate(s, result[p][k], w, s);
            }
        }
        const uint dst = low + (n >> 1) * 8342464 + (n & 1) * 8;
        ScratchBuffer[dst / 2] = char2(requantize(readF(s) * (n < 2 ? @DOWN@f : @DOWN@f * 0.5f)));
    }
}
