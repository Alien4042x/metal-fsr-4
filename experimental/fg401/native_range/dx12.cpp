#include "../dx12_replay.hpp"

#ifdef RANGE_HYBRID
#include "hybrid.hpp"
const char replayName[] = "HYBRID";
#else
const char replayName[] = "DXRANGE";
#endif

int wmain(int argc, wchar_t** argv) {
    setbuf(stdout, nullptr);
    need(argc == 2, "usage: dx12.exe DIR (cwd = capture)");
    constexpr UINT first = 168, last = 176;
    Pass passes[last - first + 1];
    for (UINT id = first; id <= last; ++id) {
        const auto name = std::to_wstring(id) + L".bin";
        const auto path = std::wstring(argv[1]) + L"\\" + name;
        WIN32_FILE_ATTRIBUTE_DATA file{};
        need(GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &file) &&
             !(file.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) &&
             !file.nFileSizeHigh && file.nFileSizeLow, "missing or invalid shader");
        const bool even = id % 2 == 0;
        passes[id - first] = {path, L"b1-" + name, file.nFileSizeLow,
                              even ? 14u : 112u, even ? 90u : 1u, even};
    }
#ifdef RANGE_HYBRID
    Hybrid bridge;
    return replay(passes, "FG401 hybrid 168-176", "first=168 last=176", true, &bridge);
#else
    return replay(passes, "FG401 passes 168-176 upload", "first=168 last=176", true);
#endif
}
