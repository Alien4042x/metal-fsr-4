#pragma once

#include <windows.h>
#include <cstdint>

using WineUnixDispatch = LONG (WINAPI*)(uint64_t, unsigned, void*);

inline WineUnixDispatch wineUnixDispatch(HMODULE ntdll) {
    auto direct = reinterpret_cast<WineUnixDispatch>(GetProcAddress(ntdll, "__wine_unix_call"));
    if (direct) return direct;

    // Wine's public-to-builtin PE interface exposes the dispatcher as data.
    auto dispatcher = reinterpret_cast<const WineUnixDispatch*>(
        GetProcAddress(ntdll, "__wine_unix_call_dispatcher"));
    return dispatcher ? *dispatcher : nullptr;
}
