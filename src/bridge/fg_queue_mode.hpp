#pragma once
#include <windows.h>
#include <cwchar>

namespace wfFgQueueMode {
// Both DLLs must agree on who owns ExecuteCommandLists. Preserve the legacy
// AMD path unless clean capture at the next submission is explicitly requested.
inline bool amdBoundaryRequested() {
    wchar_t mode[5]{};
    auto enabled = [](const wchar_t* name) {
        wchar_t value[2]{};
        return GetEnvironmentVariableW(name, value, 2) == 1 && value[0] == L'1';
    };
    return GetEnvironmentVariableW(L"METAL_FSR4_FG", mode, 5) == 3 && std::wcscmp(mode, L"amd") == 0 &&
           enabled(L"Enabled_Metal_FG") && enabled(L"METAL_FG_CAPTURE_HUDLESS") &&
           enabled(L"METAL_FG_HUD_QUEUE_BOUNDARY");
}
}
