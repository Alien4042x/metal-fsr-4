#pragma once
#include "../runtime/fsr4_full_metal_abi.h"
#include <cstring>

namespace wfLiteRecovery {
// A rejected completion marker leaves the continuation in flight. A later
// owner can enqueue just the marker on that same queue. Even a successful
// Signal only queues work, so keep the buffers until the fence catches up.
template<class Retired, class Signal, class Wait>
inline bool retire(bool& unsignaled, Retired retired, Signal signal, Wait wait) {
    if (retired()) return true;
    if (!unsignaled || !signal()) return false;
    unsignaled = false;
    wait();
    return retired();
}

// The game has already recorded draws after the upscale. Preserve their order
// even if the input fence or the native pass fails. Never replay a submission.
template<class Ready, class Native, class Tail, class Signal>
inline bool submit(Ready ready, Native native, Tail tail, Signal signal) {
    bool rendered = false;
    try {
        if (ready()) {
            native();
            rendered = true;
        }
    } catch (...) {
        // The continuation may use stale color for this one frame.
    }
    tail();
    return signal() && rendered;
}

// The upstream fence has signalled and the game's continuation already
// contains a copy from this upload buffer. Only touch it after Metal stops.
inline bool copyColor(const FullMetalArgs& a) noexcept {
    const auto& p = a.params;
    constexpr uint32_t rgba16f = 10, r11g11b10f = 26; // DXGI_FORMAT values
    const bool packed = p.format[0] == r11g11b10f;
    if (a.pending || a.op != 1 || (!packed && p.format[0] != rgba16f) ||
        !p.renderWidth || !p.renderHeight || p.renderWidth > p.width || p.renderHeight > p.height ||
        p.width > a.maxWidth || p.height > a.maxHeight) return false;

    const uint32_t bpp = packed ? 4 : 8;
    if (p.pitch[0] < uint64_t(p.renderWidth) * bpp || p.outputPitch < uint64_t(p.width) * 8 ||
        p.pitch[0] % 256 || p.outputPitch % 256) return false;
    const uint64_t srcBytes = uint64_t(p.pitch[0]) * p.renderHeight;
    const uint64_t dstBytes = uint64_t(p.outputPitch) * p.height;
    auto fits = [](uint64_t address, uint64_t bytes, uint64_t capacity) {
        return address && address <= UINTPTR_MAX && bytes <= UINTPTR_MAX - address && bytes <= capacity;
    };
    if (!fits(a.input[0], srcBytes, a.inputBytes[0]) || !fits(a.output, dstBytes, a.outputBytes) ||
        (a.input[0] < a.output + dstBytes && a.output < a.input[0] + srcBytes)) return false;

    auto nearest = [](uint32_t pos, uint32_t src, uint32_t dst) {
        return (uint64_t(pos) * src + src / 2) / dst;
    };
    const auto* input = reinterpret_cast<const unsigned char*>(uintptr_t(a.input[0]));
    auto* output = reinterpret_cast<unsigned char*>(uintptr_t(a.output));
    for (uint32_t y = 0; y < p.height; ++y) {
        const auto* row = input + nearest(y, p.renderHeight, p.height) * p.pitch[0];
        auto* dst = output + uint64_t(y) * p.outputPitch;
        for (uint32_t x = 0; x < p.width; ++x) {
            const auto* src = row + nearest(x, p.renderWidth, p.width) * bpp;
            uint16_t rgba[4];
            if (packed) {
                uint32_t rgb;
                std::memcpy(&rgb, src, sizeof(rgb));
                // Both formats use five exponent bits with bias 15. Pad the
                // unsigned mantissas with zeros to form positive half values.
                rgba[0] = uint16_t((rgb & 0x7ffu) << 4);
                rgba[1] = uint16_t(((rgb >> 11) & 0x7ffu) << 4);
                rgba[2] = uint16_t((rgb >> 22) << 5);
            } else {
                std::memcpy(rgba, src, 6);
            }
            rgba[3] = 0x3c00; // Lite always outputs opaque alpha.
            std::memcpy(dst + size_t(x) * 8, rgba, sizeof(rgba));
        }
    }
    return true;
}
}
