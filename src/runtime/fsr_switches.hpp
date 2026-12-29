#pragma once

#include <windows.h>
#include <cwchar>
#include <string>

namespace fsrSwitches {

inline std::wstring mappedOriginal(const wchar_t* key, const wchar_t* modulePath) {
    const DWORD size=GetEnvironmentVariableW(key,nullptr,0);
    if(!size||size>32767)return {};
    std::wstring entries(size,L'\0');
    const DWORD length=GetEnvironmentVariableW(key,entries.data(),size);
    if(!length||length>=size)return {};
    entries.resize(length);
    for(size_t begin=0;begin<entries.size();){
        const auto separator=entries.find(L'|',begin);
        if(separator==std::wstring::npos)break;
        const auto next=entries.find(L'|',separator+1);
        if(CompareStringOrdinal(modulePath,-1,entries.data()+begin,
                                static_cast<int>(separator-begin),TRUE)==CSTR_EQUAL)
            return entries.substr(separator+1,next==std::wstring::npos?next:next-separator-1);
        if(next==std::wstring::npos)break;
        begin=next+1;
    }
    return {};
}

// An explicit per-process switch overrides the older directory profile.
inline bool setting(const wchar_t* name, const wchar_t* ini = nullptr, const wchar_t* key = nullptr,
                    bool fallback = false) {
    wchar_t value[2]{};
    SetLastError(ERROR_SUCCESS);
    const auto length = GetEnvironmentVariableW(name, value, ARRAYSIZE(value));
    if (length || GetLastError() != ERROR_ENVVAR_NOT_FOUND)
        return length == 1 && value[0] == L'1';
    return ini && key ? GetPrivateProfileIntW(L"FSR4", key, fallback ? 1 : 0, ini) == 1 : fallback;
}

inline bool upscaler(const wchar_t* ini) {
    return setting(L"Enabled_Metal_FSR4", ini, L"Enable");
}

inline bool upgrade31(const wchar_t* ini) {
    // Explicit activation also upgrades a pinned 3.1 provider by default.
    // Legacy INI-only installations retain their opt-in UpgradeFSR31 policy.
    return setting(L"METAL_FSR4_UPGRADE31", ini, L"UpgradeFSR31", setting(L"Enabled_Metal_FSR4"));
}

inline bool frameGeneration() {
    return setting(L"Enabled_Metal_FG");
}

enum class FgRoute { original, adapter, native };

inline bool supportedBackend() {
    if (!frameGeneration()) return false;
    wchar_t backend[16]{};
    auto length = GetEnvironmentVariableW(L"GRAPHICS_BACKEND", backend, ARRAYSIZE(backend));
    if (!length) length = GetEnvironmentVariableW(L"ACTIVE_GRAPHICS_BACKEND", backend, ARRAYSIZE(backend));
    return length == 8 && !wcscmp(backend, L"d3dmetal");
}

// The same DLL is also loaded privately by the native FG path. Only an
// initialized DXGI frontend can claim presentation for the adapter.
inline unsigned adapterState(bool yield = false) {
    auto dxgi = GetModuleHandleW(L"dxgi.dll");
    using State = unsigned (WINAPI*)(unsigned);
    auto state = dxgi ? reinterpret_cast<State>(GetProcAddress(dxgi, "WfFgAdapterState")) : nullptr;
    return state ? state(yield) : 0;
}

inline FgRoute route() {
    if (!supportedBackend()) return FgRoute::original;
    switch (adapterState()) {
        case 0: return FgRoute::native;
        case 1: return FgRoute::adapter;
        default: return FgRoute::original;
    }
}

inline bool nativeFrameGeneration() { return route() == FgRoute::native; }

}
