#pragma once

// The signed 4.0.2 provider selects the 4K model for these display sizes.
// The Metal kernels share its tensor strides and cannot run the 8K model.
namespace tail401 {
constexpr bool supportsDisplay(unsigned width, unsigned height) {
    return width >= 1280 && height >= 720 && width <= 3840 && height <= 2160 &&
           !((width | height) & 1);
}
}
