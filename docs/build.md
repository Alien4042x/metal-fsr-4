# Build the Metal FSR 4.1.2 Lite package

Build from the repository root on Apple silicon. Use Python 3.10 or later,
Xcode, LLVM-MinGW and the [pinned SPIRV-Cross revision](https://github.com/KhronosGroup/SPIRV-Cross/tree/41c2648c7d1d45b9c97922af2f6ad75e26802c29).
Set `MINGW_CXX` to the x64 Windows compiler if LLVM-MinGW is installed
outside `~/llvm-mingw`. Set `winebuild` to the executable from the target
Wine runtime.

```sh
git submodule update --init src/vendor/FidelityFX-SDK
cross=/absolute/path/to/spirv-cross
winebuild=/absolute/path/to/wine/bin/winebuild
sdk="$PWD/src/vendor/FidelityFX-SDK/Kits/FidelityFX"
m=experimental/fsr412
mkdir -p .local
assets=$(mktemp -d "$PWD/.local/fsr412-build.XXXXXX")
ln -s "$sdk/signedbin/amd_fidelityfx_upscaler_vk.dll" "$assets/"
ln -s "$sdk/signedbin/amd_fidelityfx_upscaler_dx12.dll" "$assets/"
ln -s "$cross" "$assets/spirv-cross"
python3 -B "$m/lite.py" --inputs "$assets" --cross "$cross" --out "$assets/direct"
python3 -B "$m/matrix.py" --base "$assets/direct" --out "$assets/matrix" --winograd
python3 -B "$m/build_cube.py" --assets "$assets" --out "$assets/cube" --winograd
python3 -B "$m/build_cube.py" --assets "$assets" --out "$assets/game" \
  --kcd --packed-input --embed-assets --winograd --sdk240 "$sdk" --winebuild "$winebuild"

mkdir -p "$assets/lib"
cp "$assets/game/native.dylib" "$assets/lib/metal-fsr4.dylib"
for arch in x86_64-windows aarch64-windows; do
  dest="$assets/lib/wine/$arch"
  mkdir -p "$dest"
  for name in amd_fidelityfx_loader_dx12 amd_fidelityfx_upscaler_dx12; do
    cp "$assets/game/amd_fidelityfx_loader_dx12.dll" "$dest/$name.dll"
  done
done
```

The graph, shaders and weights are embedded in `lib/metal-fsr4.dylib`.
Both FidelityFX names use the same x64 adapter. The two directories cover
Wine's search paths on the supported runtimes.

Use the resulting `lib/` with the [Hedera quick start](../README.md#quick-start).
When distributing the package, include the [project license](../LICENSE) and
the [upstream notices](../licenses/THIRD-PARTY-NOTICES.txt).
