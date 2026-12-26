#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
out=.local/fg401
mkdir -p "$out"
cxx=${MINGW_CXX:-"$HOME/llvm-mingw/bin/x86_64-w64-mingw32-clang++"}
"$cxx" -std=c++17 -Wall -Wextra -Werror -O2 -static -shared experimental/fg401/adapter.cpp \
 -o "$out/amdxc64.dll" -luuid
"$cxx" -std=c++17 -Wall -Wextra -Werror -O2 -static -municode -DWF_CUBE_AMD401 \
 -Iexperimental/bridge-baseline -Isrc/runtime experimental/cube/scene.cpp -o "$out/fg401.exe" \
 -ld3d12 -ldxgi -ldxguid -ld3dcompiler -lpsapi -lbcrypt
