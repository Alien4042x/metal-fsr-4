#pragma once
// Project-owned port of the recovered WFDX WMMA shader substitution. AMD still
// creates and dispatches the FG graph; only its 78 AGS matrix shaders are
// replaced with validated standard DXIL before D3DMetal compiles them.
#include <windows.h>
#include <d3d12.h>
#include <bcrypt.h>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <mutex>
#include <string>
#include <vector>

namespace metalFgShaderCache {
struct ShaderEntry { size_t originalSize; const char* sourceHash; const char* targetHash; };
#ifdef WF_FG401_VARIANT
#include "variant_manifest.hpp"
#else
#include "fg_shader_cache_manifest.hpp"
#endif
using CreateCompute = HRESULT(STDMETHODCALLTYPE*)(ID3D12Device*,
    const D3D12_COMPUTE_PIPELINE_STATE_DESC*, REFIID, void**);
static std::atomic<CreateCompute> original{nullptr};
static std::mutex installMutex;
static std::wstring cachePath;
static std::atomic<unsigned> replaced{0};
static void** hookedTable = nullptr;
// This probe creates exactly one provider context and keeps it alive until
// after the trace. Associate the command list's PSOs with manifest hashes,
// independently of creation order.
static constexpr UINT shaderCount=sizeof(shaderEntries)/sizeof(shaderEntries[0]);
static std::atomic<void*> pipelines[shaderCount]{};
static UINT shaderIndex(ID3D12PipelineState* state){
    if(state)for(UINT i=0;i<shaderCount;++i)
        if(pipelines[i].load(std::memory_order_acquire)==state)return i;
    return UINT_MAX;
}

static bool sha256(const void* data, size_t size, char hex[65]) {
    if (size > ULONG_MAX) return false;
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_HASH_HANDLE handle = nullptr;
    unsigned char digest[32]{};
    NTSTATUS status = BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0);
    if (status >= 0) status = BCryptCreateHash(algorithm, &handle, nullptr, 0, nullptr, 0, 0);
    if (status >= 0) status = BCryptHashData(handle, (PUCHAR)data, (ULONG)size, 0);
    if (status >= 0) status = BCryptFinishHash(handle, digest, sizeof(digest), 0);
    if (handle) BCryptDestroyHash(handle);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) return false;
    for (unsigned i = 0; i < 32; ++i) std::sprintf(hex + i * 2, "%02x", digest[i]);
    hex[64] = 0;
    return true;
}

static bool readFile(const std::wstring& path, std::vector<unsigned char>& bytes) {
    HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER length{};
    bool ok = GetFileSizeEx(file, &length) && length.QuadPart > 0 &&
              length.QuadPart <= 128 * 1024 * 1024;
    if (ok) {
        bytes.resize(static_cast<size_t>(length.QuadPart));
        DWORD received = 0;
        ok = ReadFile(file, bytes.data(), static_cast<DWORD>(bytes.size()), &received, nullptr) &&
             received == bytes.size();
    }
    CloseHandle(file);
    return ok;
}

static bool isAmdShaderCaller(void* returnAddress) {
    HMODULE caller = nullptr;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                             GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                             reinterpret_cast<LPCWSTR>(returnAddress), &caller))
        return false;
#ifdef WF_FG402_CUBE
    return caller==GetModuleHandleW(L"amd_fidelityfx_framegeneration_dx12.dll");
#else
    wchar_t name[4096]{};
    if (!GetModuleFileNameW(caller, name, 4096)) return false;
    const wchar_t* base = std::wcsrchr(name, L'\\');
    return _wcsicmp(base ? base + 1 : name, L"amdxcffx64.dll") == 0;
#endif
}

static HRESULT STDMETHODCALLTYPE intercept(ID3D12Device* device,
        const D3D12_COMPUTE_PIPELINE_STATE_DESC* desc, REFIID iid, void** out) {
    auto next = original.load(std::memory_order_acquire);
    if (!next) return E_FAIL;
    if (!desc || !desc->CS.pShaderBytecode ||
        !isAmdShaderCaller(__builtin_return_address(0)))
        return next(device, desc, iid, out);
    char source[65]{};
    if (!sha256(desc->CS.pShaderBytecode, desc->CS.BytecodeLength, source)) return E_FAIL;
    const ShaderEntry* entry = nullptr;
    for (const auto& candidate : shaderEntries)
        if (candidate.originalSize == desc->CS.BytecodeLength &&
            std::strcmp(candidate.sourceHash, source) == 0) { entry = &candidate; break; }
    if (!entry) {
#ifdef WF_FG402_CUBE
        std::fprintf(stderr, "FG402 unexpected shader %s\n",source);
        return E_FAIL;
#else
        std::fprintf(stderr, "METAL_FG401 unknown AMD shader %s; forwarding unchanged\n", source);
        return next(device, desc, iid, out);
#endif
    }
    auto compile=[&](const D3D12_COMPUTE_PIPELINE_STATE_DESC* input){
        HRESULT hr=next(device,input,iid,out);
        if(SUCCEEDED(hr)&&out&&*out)pipelines[entry-shaderEntries].store(*out,std::memory_order_release);
        return hr;
    };
    if (!entry->targetHash) return compile(desc);
    std::vector<unsigned char> binary;
    std::wstring file = cachePath + L"\\";
    for (const char* c = source; *c; ++c) file.push_back(*c);
    file += L".bin";
    if (!readFile(file, binary)) {
        std::fprintf(stderr, "METAL_FG401 missing shader %s\n", source);
        return E_FAIL;
    }
    char actual[65]{};
    if (!sha256(binary.data(), binary.size(), actual) ||
        std::strcmp(actual, entry->targetHash) != 0) {
        std::fprintf(stderr, "METAL_FG401 shader integrity failed %s\n", source);
        return E_FAIL;
    }
    auto replacement = *desc;
    replacement.CS = {binary.data(), binary.size()};
    replacement.CachedPSO = {nullptr, 0};
    HRESULT hr = compile(&replacement);
    if (SUCCEEDED(hr)) {
        const unsigned n = replaced.fetch_add(1, std::memory_order_relaxed) + 1;
        if (n <= 4 || n == 78)
            std::fprintf(stderr, "METAL_FG401 shader replacement %u/78 hr=%08lx\n", n, (unsigned long)hr);
    }
    return hr;
}

static bool prepare(ID3D12Device* device) {
    if (!device) return false;
    std::lock_guard<std::mutex> guard(installMutex);
    void** table = *reinterpret_cast<void***>(device);
    if (original.load(std::memory_order_acquire)) return table == hookedTable;
    HMODULE provider = GetModuleHandleW(L"amd_fidelityfx_framegeneration_dx12.dll");
    wchar_t providerFile[4096]{};
    if (!provider || !GetModuleFileNameW(provider, providerFile, 4096)) return false;
    std::vector<unsigned char> providerBytes;
    char providerHash[65]{};
    if (!readFile(providerFile, providerBytes) ||
        !sha256(providerBytes.data(), providerBytes.size(), providerHash) ||
        std::strcmp(providerHash, providerSha256) != 0) {
        std::fprintf(stderr, "METAL_FG401 provider hash mismatch; shader hook disabled\n");
        return false;
    }
    wchar_t root[4096]{};
    DWORD n = GetEnvironmentVariableW(L"METAL_FG401_ASSET_ROOT", root, 4096);
    if (n >= 4096) return false;
    std::wstring path;
    if (n) {
        path = root;
        if (path.front() == L'/') {
            for (auto& c : path) if (c == L'/') c = L'\\';
            path = L"Z:" + path;
        }
        path += L"\\fg401-shaders";
    } else {
        // An isolated fixture can keep the cache beside its PE shim. No
        // project-wide or WFDX-specific environment variable is required.
        HMODULE shim = GetModuleHandleW(L"amdxc64.dll");
        wchar_t shimFile[4096]{};
        if (!shim || !GetModuleFileNameW(shim, shimFile, 4096)) return false;
        path = shimFile;
        auto slash = path.find_last_of(L"\\/");
        if (slash == std::wstring::npos) return false;
        path.resize(slash);
        path += L"\\fg401-shaders";
    }
    const DWORD attributes = GetFileAttributesW(path.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES || !(attributes & FILE_ATTRIBUTE_DIRECTORY)) return false;
    // Check the whole pinned set before changing a process-wide device vtable.
    for (const auto& shader : shaderEntries) {
        if (!shader.targetHash) continue;
        std::wstring file = path + L"\\";
        for (const char* c = shader.sourceHash; *c; ++c) file.push_back(*c);
        file += L".bin";
        std::vector<unsigned char> bytes;
        char hash[65]{};
        if (!readFile(file, bytes) || !sha256(bytes.data(), bytes.size(), hash) ||
            std::strcmp(hash, shader.targetHash) != 0) {
            std::fprintf(stderr, "METAL_FG401 cache verification failed %s\n", shader.sourceHash);
            return false;
        }
    }
    if (!table || !table[11] || table[11] == reinterpret_cast<void*>(&intercept)) return false;
    DWORD previous = 0;
    if (!VirtualProtect(table + 11, sizeof(void*), PAGE_READWRITE, &previous)) return false;
    auto next = reinterpret_cast<CreateCompute>(table[11]);
    cachePath = path;
    original.store(next, std::memory_order_release);
    table[11] = reinterpret_cast<void*>(&intercept);
    hookedTable = table;
    DWORD ignored = 0;
    VirtualProtect(table + 11, sizeof(void*), previous, &ignored);
#ifdef WF_FG402_CUBE
    auto adapter=GetModuleHandleW(L"amdxc64.dll");
    auto enable=adapter?reinterpret_cast<BOOL(WINAPI*)()>(GetProcAddress(adapter,"WfCubeEnableTranslatedFp8")):nullptr;
    if(!enable||!enable())return false;
#endif
    std::fprintf(stderr, "METAL_FG401 project shader cache installed entries=%u replacements=78\n",shaderCount);
    return true;
}
} // namespace metalFgShaderCache
