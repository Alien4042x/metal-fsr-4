#include <windows.h>
#include <winternl.h>
#include <cwchar>
#include <mutex>
#include "pair_abi.h"
#include "../../src/bridge/wine_unix_dispatch.hpp"

extern "C" __declspec(dllexport) int WINAPI MetalRifePair(const wchar_t* path, RifePairArgs* args) {
    if (!args || args->version != 2 || args->size != sizeof(*args)) return 100;

    using Query = LONG(NTAPI*)(HANDLE, const void*, int, void*, SIZE_T, SIZE_T*);
    auto ntdll = GetModuleHandleW(L"ntdll.dll");
    auto query = reinterpret_cast<Query>(GetProcAddress(ntdll, "NtQueryVirtualMemory"));
    auto call = wineUnixDispatch(ntdll);
    if (!query || !call) return 101;

    static std::mutex mutex;
    static uint64_t handles[2]{};
    static unsigned live = 0;
    std::lock_guard<std::mutex> lock(mutex);
    constexpr int loadUnixLibraryByName = 1002;
    constexpr int unloadUnixLibrary = 1004;

    if (!handles[0]) {
        if (args->op != 0 || !path) return 102;
        const size_t bytes = std::wcslen(path) * sizeof(wchar_t);
        if (bytes > 65532) return 103;
        UNICODE_STRING name{USHORT(bytes), USHORT(bytes + 2), const_cast<wchar_t*>(path)};
        uint64_t loaded[2]{};
        if (query(GetCurrentProcess(), &name, loadUnixLibraryByName, loaded, sizeof(loaded), nullptr)
            || !loaded[0] || !loaded[1]) return 104;
        handles[0] = loaded[0];
        handles[1] = loaded[1];
    }

    const LONG result = call(handles[1], 0, args);
    if (!result && args->completed) {
        if (args->op == 0) ++live;
        if (args->op == 2 && live) --live;
    }
    if (!live) {
        if (query(GetCurrentProcess(), &handles[0], unloadUnixLibrary, nullptr, 0, nullptr)) return 105;
        handles[0] = handles[1] = 0;
    }
    return int(result);
}
