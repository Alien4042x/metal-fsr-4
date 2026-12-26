#!/bin/sh
set -eu
cd "$(dirname "$0")/../../.."
out=.local/hud-probe/kcd2-fg401
mkdir -p "$out"
timing=
if [ "${WF_FG401_CUBE_TIMING:-0}" = 1 ]; then
  test -n "${1:-}" && test "$1" != "$out/dxgi.dll" || exit 2
  timing=-DWF_FG401_CUBE_TIMING
  if [ "${WF_FG401_QUEUE_STAMPS:-0}" = 1 ]; then
    timing="$timing -DWF_FG401_QUEUE_STAMPS"
  fi
fi
if [ "${WF_FG401_ASYNC_BUILD:-0}" = 1 ]; then
  test -z "$timing" && test -n "${1:-}" && test "$1" != "$out/dxgi.dll" || exit 2
  timing=-DWF_FG401_ASYNC
fi
"${MINGW_CXX:-$HOME/llvm-mingw/bin/x86_64-w64-mingw32-clang++}" \
  -std=c++17 -O2 -Wall -Wextra -Werror -shared -static -static-libstdc++ -static-libgcc \
  -DUNICODE -D_UNICODE -DWF_FG_DIAGNOSTIC_CAPTURE -DWF_FG401_GAME $timing \
  src/dxgi/proxy.cpp src/dxgi/exports.def -o "${1:-$out/dxgi.dll}" -ld3d12 -ldxgi -ldxguid -ld3dcompiler -lbcrypt
