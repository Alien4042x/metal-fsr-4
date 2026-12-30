#pragma once
#include "fsr4_model_presets.hpp"

// Shared by the PE adapter and Metal. The SDK 2160 tensor bucket has fixed
// strides for 1920x1080 and 960x540, irrespective of the active viewport.
// The prepass exchanges data in complete 2x2 quads.
namespace wfLite {
constexpr unsigned maxWidth = 3840, maxHeight = 2160;
constexpr unsigned dynamicBit = 2;  // op=1, params.reserved bit 0 is RCAS
constexpr unsigned capability = 0x57464c33;  // op=0, format[2], flexible extents and layouts

constexpr bool bounds(unsigned w, unsigned h) {
    return w && h && w <= maxWidth && h <= maxHeight;
}
constexpr bool output(unsigned w, unsigned h) {
    return bounds(w,h) && !((w|h)&1);
}
inline bool frame(unsigned w, unsigned h, unsigned rw, unsigned rh, bool dynamic) {
    if (!output(w,h) || !rw || !rh || rw>w || rh>h) return false;
    if (!dynamic) {
        auto preset=fsr4ModelForSize(w,h,rw,rh);
        return preset!=Fsr4ModelPreset::Unsupported && preset!=Fsr4ModelPreset::NativeAA;
    }
    // Allow rounding to a tile boundary, but never a stretched input or a
    // reduction beyond the Ultra Performance range (rounded down).
    if (rw<w/3 || rh<h/3) return false;
    const unsigned tolerance=4*(w+h);
    return rw*h<=rh*w+tolerance && rh*w<=rw*h+tolerance;
}
constexpr bool ultra(unsigned w, unsigned rw) {
    return w*100 >= rw*299;
}
// DXGI numeric values are also used by the Unix side, without Windows headers.
constexpr bool layout(unsigned color, unsigned depth, unsigned motion, unsigned exposure) {
    return (color==10 || color==26) && (depth==44 || depth==19 || depth==41) &&
           motion==34 && (exposure==54 || exposure==41 || exposure==2);
}
}
