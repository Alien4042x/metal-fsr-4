#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
dir=experimental/fg401/tail
out=.local/fg401/tail
mkdir -p "$out"
build_game_metal() {
    xcrun clang++ -fobjc-arc -std=c++17 -O3 -Wall -Wextra -Werror -arch arm64 \
        -framework Foundation -framework Metal -DTAIL_GAME_CACHE "$@" "$dir/metal.mm"
}
build_game_metal -dynamiclib -o "$out/game.dylib"
build_game_metal -DTAIL_PREFLIGHT -o "$out/game-preflight"
