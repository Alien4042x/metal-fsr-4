// Winograd F(2x2, 3x3). Each lane holds two channels per 8-wide fragment.
// Input points at the first padded texel of a 4x4 patch. Stride counts char2.
// Pass 1 and POST mask all edges. Pass 2 uses the padded tensor.
struct WinogradQuad {
    half2 center[4][2];
    float2 spatial[4][2];
};

inline simdgroup_half8x8 winogradPair(half2 v) {
    simdgroup_half8x8 m;
    m.thread_elements()[0] = v.x;
    m.thread_elements()[1] = v.y;
    return m;
}

template<uint Stride, bool TopLeft, bool BottomRight>
inline WinogradQuad winograd16(const device char2* input, constant half2* filters,
                               uint x, uint y, uint lane, uint2 extent=uint2(0)) {
    // Eight 2x2 output quads per SIMD group. All 16 signed input
    // channels are split across two 8-wide SIMD matrix fragments.
    WinogradQuad result;
    half2 tile[2][4][4];
    #pragma unroll
    for (uint k = 0; k < 2; ++k) {
        #pragma unroll
        for (uint y0 = 0; y0 < 4; ++y0) {
            half2 d[4];
            #pragma unroll
            for (uint x0 = 0; x0 < 4; ++x0) {
                const uint addr = y0 * Stride + x0 * 8 + k * 4;
                const bool valid = (!TopLeft || (x + x0 > 0 && y + y0 > 0)) &&
                                   (!BottomRight || (x + x0 <= extent.x && y + y0 <= extent.y));
                d[x0] = valid ? half2(input[addr]) : half2(0);
            }
            if (y0 == 1 || y0 == 2) {
                result.center[2 * (y0 - 1)][k] = d[1];
                result.center[2 * (y0 - 1) + 1][k] = d[2];
            }
            tile[k][y0][0] = d[0] - d[2];
            tile[k][y0][1] = d[1] + d[2];
            tile[k][y0][2] = d[2] - d[1];
            tile[k][y0][3] = d[1] - d[3];
        }
    }

    // Transform vertically, accumulate in FP32, then invert one column
    // at a time. Integer bounds are checked before emitting the shader.
    float2 columns[4][2][2];
    #pragma unroll
    for (uint i = 0; i < 4; ++i) {
        half2 v[2][4];
        #pragma unroll
        for (uint k = 0; k < 2; ++k) {
            v[k][0] = tile[k][0][i] - tile[k][2][i];
            v[k][1] = tile[k][1][i] + tile[k][2][i];
            v[k][2] = tile[k][2][i] - tile[k][1][i];
            v[k][3] = tile[k][1][i] - tile[k][3][i];
        }
        #pragma unroll
        for (uint n = 0; n < 2; ++n) {
            float2 z[4];
            #pragma unroll
            for (uint j = 0; j < 4; ++j) {
                const uint base = ((4 * j + i) * 4 + n) * 32 + lane;
                simdgroup_float8x8 a(0.0f);
                simdgroup_multiply_accumulate(a, winogradPair(v[0][j]), winogradPair(filters[base]), a);
                simdgroup_multiply_accumulate(a, winogradPair(v[1][j]), winogradPair(filters[base + 64]), a);
                z[j] = float2(a.thread_elements()[0], a.thread_elements()[1]);
            }
            columns[i][0][n] = z[0] + z[1] + z[2];
            columns[i][1][n] = z[1] - z[2] - z[3];
        }
    }
    #pragma unroll
    for (uint j = 0; j < 2; ++j) {
        #pragma unroll
        for (uint n = 0; n < 2; ++n) {
            result.spatial[2*j][n] = (columns[0][j][n] + columns[1][j][n] + columns[2][j][n]) * 0.25f;
            result.spatial[2*j+1][n] = (columns[1][j][n] - columns[2][j][n] - columns[3][j][n]) * 0.25f;
        }
    }
    return result;
}
