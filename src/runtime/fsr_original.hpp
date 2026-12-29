#pragma once

#include <windows.h>
#include <bcrypt.h>
#include <algorithm>
#include <array>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

// Wine maps a builtin at the name requested by the game. Reloading that
// name (even by absolute path) would return the adapter itself. Open the
// file as data and publish a private, versioned copy under a different name.
namespace fsrOriginal {
using Names = std::vector<std::wstring>;

inline bool directory(const std::wstring& path) {
    const auto flags = GetFileAttributesW(path.c_str());
    return flags != INVALID_FILE_ATTRIBUTES &&
        (flags & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) == FILE_ATTRIBUTE_DIRECTORY;
}

inline bool inputs(const std::wstring& dir, const std::wstring& source, Names& names) {
    WIN32_FIND_DATAW entry{};
    HANDLE search = FindFirstFileW((dir + L"*.dll").c_str(), &entry);
    if (search == INVALID_HANDLE_VALUE) return false;
    bool found = false;
    do {
        if (entry.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) continue;
        const auto* file = entry.cFileName;
        if (!_wcsicmp(file, source.c_str())) found = true;
        else if ((!_wcsnicmp(file, L"amd", 3) && _wcsicmp(file, L"amd-fg-original.dll")) ||
                 !_wcsicmp(file, L"dxcompiler.dll") || !_wcsicmp(file, L"dxil.dll"))
            names.emplace_back(file);
    } while (FindNextFileW(search, &entry));
    const auto error = GetLastError();
    FindClose(search);
    if (!found || error != ERROR_NO_MORE_FILES) return false;
    std::sort(names.begin(), names.end());
    names.insert(names.begin(), source);
    return true;
}

struct Digest {
    BCRYPT_ALG_HANDLE alg{};
    BCRYPT_HASH_HANDLE hash{};
    ~Digest() {
        if (hash) BCryptDestroyHash(hash);
        if (alg) BCryptCloseAlgorithmProvider(alg, 0);
    }
    bool start() {
        return !BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) &&
               !BCryptCreateHash(alg, &hash, nullptr, 0, nullptr, 0, 0);
    }
    bool add(const void* data, ULONG size) {
        return !BCryptHashData(hash, (PUCHAR)data, size, 0);
    }
    std::wstring finish() {
        unsigned char bytes[32];
        if (BCryptFinishHash(hash, bytes, sizeof(bytes), 0)) return {};
        const wchar_t hex[] = L"0123456789abcdef";
        std::wstring result;
        for (auto byte : bytes) { result += hex[byte >> 4]; result += hex[byte & 15]; }
        return result;
    }
};

// Hash the names, lengths and contents of the complete set. Loader-local
// effect DLLs must change together when the game updates its SDK.
inline std::wstring fingerprint(const std::wstring& dir, const Names& names, const wchar_t* alias, bool staged) {
    Digest digest;
    // Include the alias so older cache layouts cannot mask a new original.
    if (!digest.start() || !digest.add(alias, (wcslen(alias)+1)*sizeof(wchar_t))) return {};
    auto bytes = std::make_unique<std::array<unsigned char, 256 * 1024>>();
    for (size_t i = 0; i < names.size(); ++i) {
        const auto& file = names[i];
        const auto path = dir + (i == 0 && staged ? alias : file.c_str());
        const auto flags = GetFileAttributesW(path.c_str());
        if (flags & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) return {};
        HANDLE handle = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                                    OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
        if (handle == INVALID_HANDLE_VALUE) return {};
        LARGE_INTEGER size{};
        bool ok = GetFileSizeEx(handle, &size) && digest.add(file.c_str(), (file.size()+1)*sizeof(wchar_t)) &&
                  digest.add(&size, sizeof(size));
        bool first = true;
        while (ok && size.QuadPart > 0) {
            DWORD read = 0;
            ok = ReadFile(handle, bytes->data(), bytes->size(), &read, nullptr) && read &&
                 digest.add(bytes->data(), read);
            // A Wine placeholder or another copy of this builtin is never
            // an original provider. Loading it under our alias would recurse.
            if (ok && !i && first)
                ok = read >= 85 && !std::memcmp(bytes->data(), "MZ", 2) &&
                     std::memcmp(bytes->data() + 64, "Wine builtin DLL", 17) &&
                     std::memcmp(bytes->data() + 64, "Wine placeholder DLL", 21);
            first = false;
            size.QuadPart -= read;
        }
        CloseHandle(handle);
        if (!ok || size.QuadPart || (!i && first)) return {};
    }
    return digest.finish();
}

// The AMD loader looks next to the executable before its own directory.
// If it has already been wrapped, serve its sibling from that same snapshot
// without adding the 4.1.2 version or installing the FG callbacks twice.
inline std::wstring sibling(const std::wstring& dir, const std::wstring& file) {
    auto combined = GetModuleHandleW(L"amd_fidelityfx_loader_dx12.dll");
    if (!combined || !GetProcAddress(combined, "wfFsr4GetContextStatus")) return {};
    auto original = GetModuleHandleW(L"wf_original_fidelityfx_loader_dx12.dll");
    if (!original) return {};
    wchar_t path[32768];
    auto length = GetModuleFileNameW(combined, path, ARRAYSIZE(path));
    if (!length || length >= ARRAYSIZE(path) ||
        _wcsicmp(path, (dir + L"amd_fidelityfx_loader_dx12.dll").c_str())) return {};
    length = GetModuleFileNameW(original, path, ARRAYSIZE(path));
    if (!length || length >= ARRAYSIZE(path)) return {};
    std::wstring snapshot(path, length);
    snapshot.resize(snapshot.find_last_of(L"\\/") + 1);
    if (snapshot.empty()) return {};
    const auto candidate = snapshot + file;
    const auto flags = GetFileAttributesW(candidate.c_str());
    if (flags & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) return {};
    return candidate;
}

inline std::wstring resolve(const std::wstring& module, const wchar_t* alias, bool& nested) {
    const auto slash = module.find_last_of(L"\\/");
    if (slash == std::wstring::npos) return {};
    const auto dir = module.substr(0, slash + 1);
    const auto file = module.substr(slash + 1);
    if (_wcsicmp(file.c_str(), L"amd_fidelityfx_loader_dx12.dll")) {
        const auto original = sibling(dir, file);
        if (!original.empty()) {
            nested = true;
            return original;
        }
        if (!_wcsicmp(file.c_str(), L"amd_fidelityfx_upscaler_dx12.dll"))
            alias = L"wf_original_fidelityfx_upscaler_dx12.dll";
    }
    wchar_t local[4096]{};
    const DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", local, ARRAYSIZE(local));
    if (n < 3 || n >= ARRAYSIZE(local) || local[1] != ':' || local[2] != '\\') return {};
    const auto cache = std::wstring(local, n) + L"\\.hedera-fsr4";
    if (!CreateDirectoryW(cache.c_str(), nullptr) && !directory(cache)) return {};

    Names names;
    if (!inputs(dir, file, names)) return {};
    const auto key = fingerprint(dir, names, alias, false);
    if (key.empty()) return {};
    const auto target = cache + L"\\" + key;
    const auto result = target + L"\\" + alias;
    if (!directory(target)) {
        const auto temp = target + L"." + std::to_wstring(GetCurrentProcessId()) + L"." +
                          std::to_wstring(GetCurrentThreadId()) + L"." + std::to_wstring(GetTickCount64());
        if (!CreateDirectoryW(temp.c_str(), nullptr)) return {};
        Names copies;
        for (size_t i = 0; i < names.size(); ++i) {
            auto path = temp + L"\\" + (i ? names[i].c_str() : alias);
            if (!CopyFileW((dir + names[i]).c_str(), path.c_str(), TRUE)) break;
            copies.push_back(path);
        }
        // Never expose a partial set to another process starting the same game.
        if (copies.size() != names.size() || fingerprint(temp + L"\\", names, alias, true) != key ||
            !MoveFileW(temp.c_str(), target.c_str())) {
            for (const auto& file : copies) {
                SetFileAttributesW(file.c_str(), FILE_ATTRIBUTE_NORMAL);
                DeleteFileW(file.c_str());
            }
            RemoveDirectoryW(temp.c_str());
        } else return result;
    }
    return directory(target) && fingerprint(target + L"\\", names, alias, true) == key ? result : std::wstring{};
}
}
