#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
dir=experimental/fg401/tail
out=.local/fg401/tail
mkdir -p "$out"
build_tail_metal() {
    xcrun clang++ -fobjc-arc -std=c++17 -O3 -Wall -Wextra -Werror -arch arm64 \
        -framework Foundation -framework Metal "$@" "$dir/metal.mm"
}
build_tail_metal -dynamiclib -o "$out/tail.dylib"
build_tail_metal -DTAIL_PREFLIGHT -o "$out/compile"
