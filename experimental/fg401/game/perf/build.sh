#!/bin/sh
set -eu
cd "$(dirname "$0")/../../../.."
out=.local/fg401/cube-optim
mkdir -p "$out"
build_native() {
    xcrun clang++ -fobjc-arc -std=c++17 -O3 -Wall -Wextra -Werror -arch arm64 \
        -framework Foundation -framework Metal -DTAIL_GAME_CACHE -DTAIL_CUBE_PINNED \
        -dynamiclib "$@" experimental/fg401/tail/metal.mm
}
build_native -o "$out/pinned.dylib"
build_native -DTAIL_CUBE_COUNTERS -o "$out/counters.dylib"
WF_FG401_CUBE_TIMING=1 sh experimental/fg401/game/build.sh "$out/cube-only.dll"
