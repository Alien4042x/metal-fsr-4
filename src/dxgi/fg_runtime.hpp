#pragma once

#include <windows.h>
#include <cstring>
#include <cwchar>
#include <string>
#include "../runtime/fsr_switches.hpp"

namespace wfFgRuntime {

inline std::wstring d3dmetalDxgiPath()
{
    wchar_t backend[16]{};
    auto length = GetEnvironmentVariableW(L"GRAPHICS_BACKEND", backend, ARRAYSIZE(backend));
    if (!length)
        length = GetEnvironmentVariableW(L"ACTIVE_GRAPHICS_BACKEND", backend, ARRAYSIZE(backend));
    if (length != 8 || wcscmp(backend, L"d3dmetal")) return {};

    wchar_t root[4096]{};
    length = GetEnvironmentVariableW(L"D3DMETAL_RUNTIME_DIR", root, ARRAYSIZE(root));
    if (!length || length >= ARRAYSIZE(root) || root[0] != L'/') return {};
    std::wstring path = L"Z:";
    for (DWORD i = 0; i < length; ++i)
        path += root[i] == L'/' ? L'\\' : root[i];
    if (path.back() != L'\\') path += L'\\';
    return path + L"wine\\aarch64-windows\\dxgi.dll";
}

#ifdef WF_FG_PACKED_ASSETS
// The provider looks up amdxc64 by basename. Loading a second copy would
// enable translation on a different instance than the one the provider sees.
inline std::wstring matrixAdapterPath(const std::wstring& directory)
{
    const auto packaged = directory + L"amdxc64.dll";
    wchar_t system[MAX_PATH];
    const auto length = GetSystemDirectoryW(system, ARRAYSIZE(system));
    if (!length || length >= ARRAYSIZE(system)) return packaged;
    const auto builtin = std::wstring(system, length) + L"\\amdxc64.dll";

    const auto loaded = GetModuleHandleW(L"amdxc64.dll");
    if (loaded) {
        wchar_t path[4096];
        const auto size = GetModuleFileNameW(loaded, path, ARRAYSIZE(path));
        if (!size || size >= ARRAYSIZE(path)) return {};
        if (!_wcsicmp(path, packaged.c_str())) return packaged;
        if (_wcsicmp(path, builtin.c_str()) || !GetProcAddress(loaded, "WfCubeEnableTranslatedFp8")) return {};
    }

    // Older prefixes have only the packaged adapter. Leave a native driver
    // in system32 alone, even if it exports the AMD factory entry point.
    constexpr char signature[] = "Wine builtin DLL";
    char header[sizeof(IMAGE_DOS_HEADER) + sizeof(signature)];
    DWORD read = 0;
    HANDLE file = CreateFileW(builtin.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                              nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return loaded ? std::wstring{} : packaged;
    const bool match = ReadFile(file, header, sizeof(header), &read, nullptr) && read == sizeof(header) &&
                       !std::memcmp(header, "MZ", 2) &&
                       !std::memcmp(header + sizeof(IMAGE_DOS_HEADER), signature, sizeof(signature));
    CloseHandle(file);
    if (match) return builtin;
    return loaded ? std::wstring{} : packaged;
}

inline bool defaultValue(const wchar_t* name, const wchar_t* value)
{
    SetLastError(ERROR_SUCCESS);
    if (GetEnvironmentVariableW(name, nullptr, 0) || GetLastError() != ERROR_ENVVAR_NOT_FOUND) return true;
    return SetEnvironmentVariableW(name, value);
}

inline bool packedProfileReady(HMODULE module)
{
    if (!fsrSwitches::supportedBackend()) return false;

    wchar_t path[4096]{};
    auto length = GetModuleFileNameW(module, path, ARRAYSIZE(path));
    if (!length || length >= ARRAYSIZE(path)) return false;
    std::wstring directory(path, length);
    const auto separator = directory.find_last_of(L"\\/");
    if (separator == std::wstring::npos) return false;
    directory.resize(separator + 1);
    if (!directory.compare(0, 5, L"unix\\")) directory.replace(0, 5, L"Z:\\");
    else if (!directory.compare(0, 9, L"\\\\?\\unix\\")) directory.replace(0, 9, L"Z:\\");
    if (directory.size() < 3 || directory[1] != L':' || directory[2] != L'\\') return false;
    const auto adapter = matrixAdapterPath(directory);
    const auto provider = directory + L"amd_fidelityfx_framegeneration_dx12.dll";
    const auto metal = directory + L"metal-fg.dylib";
    for (const auto* file : {&adapter, &provider, &metal}) {
        const auto attributes = GetFileAttributesW(file->c_str());
        if (attributes == INVALID_FILE_ATTRIBUTES || (attributes & FILE_ATTRIBUTE_DIRECTORY)) return false;
    }

    // Keep diagnostic overrides usable. Populate the proven profile before
    // the first factory returns to the game or the upscaler binds its queue.
    const auto nativePath = L"\\??\\" + metal;
    return defaultValue(L"METAL_FG401_ADAPTER", adapter.c_str()) &&
           defaultValue(L"METAL_FSR4_ORIGINAL_FG", provider.c_str()) &&
           defaultValue(L"WF_FG401_TAIL_LIB", nativePath.c_str()) &&
           defaultValue(L"METAL_FSR4_FG", L"amd") &&
           defaultValue(L"METAL_FG401_GAME", L"1") &&
           defaultValue(L"METAL_FG401_CAMERA", L"auto") &&
           defaultValue(L"METAL_FG401_ASYNC", L"1") &&
           defaultValue(L"METAL_FG_EARLY_RECORD", L"1") &&
           defaultValue(L"METAL_FG401_UI_CORRECTION", L"1") &&
           defaultValue(L"METAL_FG401_LATENCY", L"4") &&
           defaultValue(L"METAL_FG_HANDOFF", L"park") &&
           defaultValue(L"METAL_FG_CAPTURE_HUDLESS", L"1") &&
           defaultValue(L"METAL_FG_REQUIRE_EARLY_HUDLESS", L"1") &&
           defaultValue(L"METAL_FG_HUD_QUEUE_BOUNDARY", L"1");
}
#endif

}
