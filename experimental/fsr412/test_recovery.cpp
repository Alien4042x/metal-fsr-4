// Standalone CPU test. Build with clang++ -std=c++17 test_recovery.cpp.
#include "../../src/bridge/lite_recovery.hpp"
#include <array>
#include <cassert>

int main() {
    for (bool delayed : {false,true}) {
        unsigned signals = 0, waits = 0;
        bool missing = true, done = false;
        auto reclaim = [&] {
            return wfLiteRecovery::retire(missing, [&] { return done; },
                [&] { return ++signals > 1; }, [&] { ++waits; done = !delayed; });
        };
        assert(!reclaim() && missing && signals == 1 && !waits);
        assert(reclaim() == !delayed && !missing && signals == 2 && waits == 1);
        assert(reclaim() == !delayed && signals == 2 && waits == 1);
        done = true;
        assert(reclaim() && signals == 2 && waits == 1);
    }

    for (unsigned fault = 0; fault <= 4; ++fault) {
        unsigned calls = 0;
        bool ok = wfLiteRecovery::submit(
            [&] { calls = calls*10+1; if (fault == 1) throw 1; return fault != 2; },
            [&] { calls = calls*10+2; if (fault == 3) throw 2; },
            [&] { calls = calls*10+3; },
            [&] { calls = calls*10+4; return fault != 4; });
        assert(ok == (fault == 0));
        assert(calls == (fault == 1 || fault == 2 ? 134u : 1234u));
    }

    std::array<uint16_t, 2 * 128> input{};
    std::array<uint16_t, 3 * 256> output{};
    FullMetalArgs a{};
    a.op = 1;
    a.input[0] = uintptr_t(input.data());
    a.inputBytes[0] = sizeof(input);
    a.output = uintptr_t(output.data());
    a.outputBytes = sizeof(output);
    auto& p = a.params;
    p.width = a.maxWidth = 5;
    p.height = a.maxHeight = 3;
    p.renderWidth = 3;
    p.renderHeight = 2;
    p.format[0] = 10;
    p.pitch[0] = 256;
    p.outputPitch = 512;

    // Distinct half values expose row padding, sampling and alpha mistakes.
    input.fill(0xdead);
    output.fill(0xbeef);
    for (unsigned y = 0; y < 2; ++y)
        for (unsigned x = 0; x < 3; ++x)
            for (unsigned c = 0; c < 3; ++c)
                input[y * 128 + x * 4 + c] = uint16_t(0xbc00 + y * 16 + x * 4 + c);
    assert(wfLiteRecovery::copyColor(a));
    const unsigned sx[] = {0, 0, 1, 2, 2}, sy[] = {0, 1, 1};
    for (unsigned y = 0; y < 3; ++y) {
        for (unsigned x = 0; x < 5; ++x) {
            const auto* pixel = &output[y * 256 + x * 4];
            for (unsigned c = 0; c < 3; ++c)
                assert(pixel[c] == input[sy[y] * 128 + sx[x] * 4 + c]);
            assert(pixel[3] == 0x3c00);
        }
        for (unsigned i = 20; i < 256; ++i) assert(output[y * 256 + i] == 0xbeef);
    }

    p.format[0] = 26;
    const uint32_t packed[] = {0x3c0u | (0x400u << 11) | (0x1c0u << 22),
                               1u | (0x7bfu << 11) | (0x3dfu << 22),
                               0x7c0u | (0x7e0u << 11) | (0x3f0u << 22)};
    std::memcpy(input.data() + 128, packed, sizeof(packed));
    const uint16_t expected[][4] = {{0x3c00, 0x4000, 0x3800, 0x3c00},
                                    {0x0010, 0x7bf0, 0x7be0, 0x3c00},
                                    {0x7c00, 0x7e00, 0x7e00, 0x3c00}};
    assert(wfLiteRecovery::copyColor(a));
    for (unsigned x = 0; x < 5; ++x)
        assert(!std::memcmp(&output[512 + x * 4], expected[sx[x]], 8));

    output.fill(0xbeef);
    const auto untouched = output;
    auto reject = [&](auto change) {
        auto bad = a;
        change(bad);
        assert(!wfLiteRecovery::copyColor(bad));
        assert(output == untouched);
    };
    reject([](auto& b) { b.pending = 1; });
    reject([](auto& b) { b.op = 2; });
    reject([](auto& b) { b.params.format[0] = 2; });
    reject([](auto& b) { b.params.renderHeight = 0; });
    reject([](auto& b) { b.params.renderWidth = 6; });
    reject([](auto& b) { b.params.width = 6; });
    reject([](auto& b) { b.params.outputPitch = 0; });
    reject([](auto& b) { b.params.pitch[0] = 255; });
    reject([](auto& b) { b.params.renderWidth = b.params.width = b.maxWidth = 65; });
    reject([](auto& b) { --b.inputBytes[0]; });
    reject([](auto& b) { --b.outputBytes; });
    reject([](auto& b) { b.input[0] = 0; });
    reject([](auto& b) { b.input[0] = b.output + 16; });
    reject([](auto& b) { b.output = UINTPTR_MAX - 100; });
}
