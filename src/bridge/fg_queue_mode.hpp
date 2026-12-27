#pragma once
#include <windows.h>
#include <cwchar>

namespace wfFgQueueMode {
inline constexpr char bindName[] = "WfFgBindQueueObserver";

// An unset provider retains the default AMD forwarding route. An obsolete
// explicit selection must never silently turn into a different generator.
inline bool amdSelected(bool allowDefault) {
    wchar_t mode[5]{};
    const auto length = GetEnvironmentVariableW(L"METAL_FSR4_FG", mode, 5);
    return (!length && allowDefault) || (length == 3 && std::wcscmp(mode, L"amd") == 0);
}

// Both DLLs must agree on who owns ExecuteCommandLists. Preserve the legacy
// AMD path unless clean capture at the next submission is explicitly requested.
inline bool amdBoundaryRequested() {
    auto enabled = [](const wchar_t* name) {
        wchar_t value[2]{};
        return GetEnvironmentVariableW(name, value, 2) == 1 && value[0] == L'1';
    };
    return amdSelected(false) &&
           enabled(L"Enabled_Metal_FG") && enabled(L"METAL_FG_CAPTURE_HUDLESS") &&
           enabled(L"METAL_FG_HUD_QUEUE_BOUNDARY");
}
}
