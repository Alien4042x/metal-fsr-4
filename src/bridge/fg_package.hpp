#pragma once
#include <windows.h>
#include <string>

namespace wfFgPackage {
inline std::wstring wineDirectory() {
    wchar_t value[4096]{};
    const auto length = GetEnvironmentVariableW(L"WINEDLLDIR0", value, ARRAYSIZE(value));
    if (!length || length >= ARRAYSIZE(value)) return {};
    std::wstring path(value, length);
    if (path.compare(0, 9, L"\\??\\unix\\") == 0 || path.compare(0, 9, L"\\\\?\\unix\\") == 0)
        path.replace(0, 9, L"Z:\\");
    else if (path.compare(0, 4, L"\\??\\") == 0)
        path.erase(0, 4);
    if (path.size() < 3 || path[1] != L':' || path[2] != L'\\') return {};
    if (path.back() != L'\\') path += L'\\';
    return path;
}

inline std::wstring directory() {
    const auto wine = wineDirectory();
    return wine.empty() ? wine : wine + L"fg-4.0.2\\";
}

inline std::wstring upscalerLibrary() {
    wchar_t configured[4096]{};
    const auto length = GetEnvironmentVariableW(L"METAL_FSR4_LIBRARY", configured, ARRAYSIZE(configured));
    if (length >= ARRAYSIZE(configured)) return {};
    if (length) return configured;
    auto wine = wineDirectory();
    if (wine.size() < 7 || _wcsicmp(wine.c_str() + wine.size() - 6, L"\\wine\\")) return {};
    wine.resize(wine.size() - 5);
    return L"\\??\\" + wine + L"metal-fsr4.dylib";
}

inline HMODULE helper(const std::wstring& directory) {
    if (directory.empty()) return nullptr;
    return LoadLibraryExW((directory + L"dxgi.dll").c_str(), nullptr,
                          LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
}
}
