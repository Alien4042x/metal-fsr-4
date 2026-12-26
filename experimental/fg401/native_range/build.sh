#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
dir=experimental/fg401/native_range
out=.local/fg401/native_range
mkdir -p "$out"
cxx=${MINGW_CXX:-"$HOME/llvm-mingw/bin/x86_64-w64-mingw32-clang++"}
compile_range_metal() {
    xcrun clang++ -fobjc-arc -std=c++17 -O3 -Wall -Wextra -Werror -arch arm64 \
        -framework Foundation -framework Metal "$@"
}
compile_range_dx12() {
    "$cxx" -std=c++17 -O2 -Wall -Wextra -Werror -static -municode "$@" -ld3d12 -ldxgi -ldxguid
}
compile_range_metal "$dir/replay.mm" -o "$out/replay"
compile_range_metal -dynamiclib "$dir/bridge.mm" -o "$out/bridge.dylib"
compile_range_dx12 "$dir/dx12.cpp" -o "$out/dx12.exe"
compile_range_dx12 -DRANGE_HYBRID "$dir/dx12.cpp" -o "$out/hybrid.exe"
