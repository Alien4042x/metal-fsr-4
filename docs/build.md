# Build the Metal FSR 4.1.2 Lite package

Build from the repository root on Apple silicon. Use Python 3.10 or later,
Xcode and the [pinned SPIRV-Cross revision](https://github.com/KhronosGroup/SPIRV-Cross/tree/41c2648c7d1d45b9c97922af2f6ad75e26802c29).
Download the Apple silicon macOS build from the [LLVM-MinGW releases](https://github.com/mstorsjo/llvm-mingw/releases).
Extract it to `~/llvm-mingw` or set `MINGW_CXX` to its
`bin/x86_64-w64-mingw32-clang++`. Set `winebuild` to the executable from the
target Wine runtime.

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

package="$assets/package"
mkdir -p "$package/lib" "$package/licenses"
cp "$assets/game/native.dylib" "$package/lib/metal-fsr4.dylib"
for arch in x86_64-windows aarch64-windows; do
  dest="$package/lib/wine/$arch"
  mkdir -p "$dest"
  for name in amd_fidelityfx_loader_dx12 amd_fidelityfx_upscaler_dx12; do
    cp "$assets/game/amd_fidelityfx_loader_dx12.dll" "$dest/$name.dll"
  done
done
cp LICENSE "$package/"
cp licenses/*.txt "$package/licenses/"
cp "$sdk/docs/license.md" "$package/licenses/AMD-SDK-2.4.0.md"
```

The graph, shaders and weights are embedded in `lib/metal-fsr4.dylib`.
Both FidelityFX names use the same x64 adapter. The two directories cover
Wine's search paths on the supported runtimes.

Use `$package/lib/` with the [Hedera quick start](../README.md#quick-start).
For distribution, archive the contents of `$package` so the binaries ship
with the [project license](../LICENSE) and
[third-party notices](../licenses/THIRD-PARTY-NOTICES.txt).

## AMD Frame Generation add-on

Initialize the pinned SDK submodule and provide the verified loose-file
FG 4.0.2 ZIP, including its shader manifest and license notices.

```sh
python3 -B experimental/fg402/pack_release.py "$loose_fg_zip" "$packed_fg_zip"
```

The packed ZIP supplies its own Steam launch instructions. For an engine
build, stage it with Hedera's FG patch and add-on staging script. The packer
checks the SDK header and shader asset digests before building the ZIP.
