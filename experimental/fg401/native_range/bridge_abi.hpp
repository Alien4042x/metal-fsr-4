#pragma once
#include <stdint.h>

// Fixed test-only ABI. Context and all mapped buffers live in one Wine process.
struct RangeArgs {
    uint32_t version, length, op, passes;
    uint64_t weights, constants, src, dst;
    uint64_t transfer;
    double gpuMs;
    uint32_t completed, reserved;
};
static_assert(sizeof(RangeArgs) == 72);
constexpr uint64_t rangeTransfer = 16ull * 1024 * 1024;
