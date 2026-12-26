#pragma once
// WineForge-Internal: fsr4/diagnostic-present-counters-v1.
#include <dxgi1_6.h>
#include <cstdio>

namespace wfGameFg {
// Only used in diagnostic builds under the swap's presentation lock. Sample
// cumulative counts without draining the asynchronous presentation queue.
class PresentCounters {
    FILE* file = nullptr;
    bool started = false;
    LONGLONG frequency = 0, start = 0, previous = 0;
    unsigned submitted = 0, rejected = 0, queueCopies = 0;
public:
    ~PresentCounters() { if (file) std::fclose(file); }
    void copiedAtQueue() { ++queueCopies; }
    void sample(IDXGISwapChain4* chain, HRESULT hr, const char* mode, UINT width, UINT height, UINT renderWidth, UINT renderHeight,
                unsigned generated, unsigned failures, unsigned captured, unsigned missed) {
        if (!started) {
            started = true;
            wchar_t path[MAX_PATH]{};
            const DWORD n = GetEnvironmentVariableW(L"METAL_FG_PRESENT_LOG", path, MAX_PATH);
            if (n < 4 || n >= MAX_PATH || path[1] != L':' || path[2] != L'\\') return;
            LARGE_INTEGER rate{};
            if (!QueryPerformanceFrequency(&rate) || rate.QuadPart <= 0) return;
            frequency = rate.QuadPart;
            file = _wfopen(path, L"wbx");
            if (!file) { std::fputs("FG_PRESENT_LOG unavailable=output\n", stderr); return; }
            std::fputs("time_us,mode,width,height,render_width,render_height,game_ok,other_status,generated,failures,captured,queue_copies,missing,dxgi_hr,dxgi_count,stats_hr,stats_count\n", file);
        }
        if (!file) return;
        if (hr == S_OK) ++submitted;
        else ++rejected;
        LARGE_INTEGER tick{};
        if (!QueryPerformanceCounter(&tick)) return;
        if (!start) start = tick.QuadPart;
        const double us = double(tick.QuadPart - start) * 1.0e6 / double(frequency);
        std::fprintf(file, "%.0f,%s,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,%u,", us, mode, width, height,
                     renderWidth, renderHeight, submitted, rejected, generated, failures,
                     captured, queueCopies, missed);
        if (previous && tick.QuadPart - previous < frequency / 2) {
            std::fputs(",,,\n", file);
            return;
        }
        previous = tick.QuadPart;
        UINT count = 0;
        DXGI_FRAME_STATISTICS stats{};
        const HRESULT a = chain->GetLastPresentCount(&count);
        const HRESULT b = chain->GetFrameStatistics(&stats);
        std::fprintf(file,"%08lx,", static_cast<unsigned long>(a));
        if (a == S_OK) std::fprintf(file,"%u",count);
        std::fprintf(file,",%08lx,",static_cast<unsigned long>(b));
        if (b == S_OK) std::fprintf(file,"%u",stats.PresentCount);
        std::fputc('\n',file);
        if (std::fflush(file) || std::ferror(file)) {
            std::fputs("FG_PRESENT_LOG unavailable=write\n", stderr);
            std::fclose(file);
            file = nullptr;
        }
    }
};
}
