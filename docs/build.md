# Build Metal FSR 4

Build on Apple silicon with Xcode, Python 3.10 or later, the target Wine
runtime’s `winebuild` and [LLVM-MinGW for macOS](https://github.com/mstorsjo/llvm-mingw/releases).
Extract the toolchain to `~/llvm-mingw` or set `MINGW_CXX` to its
`bin/x86_64-w64-mingw32-clang++`. Use the [pinned SPIRV-Cross revision](https://github.com/KhronosGroup/SPIRV-Cross/tree/41c2648c7d1d45b9c97922af2f6ad75e26802c29).

## Build and verify

Run these commands at the repository root. Set `FG_ZIP` to an existing
combined package, a packed FG add-on or the verified loose shader archive.
The translated FG shader set is a required build input. The SDK checkout
alone does not contain it.

```sh
git submodule update --init src/vendor/FidelityFX-SDK
export SPIRV_CROSS=/path/to/spirv-cross
export WINEBUILD=/path/to/wine/bin/winebuild
export FG_ZIP=/path/to/metal-fsr4-macos-arm64.zip
./build.sh build
./build.sh verify
```

The build pins AMD FSR SDK 2.4.0, validates the FG shader set, compiles both
macOS libraries and builds the Windows adapters. The original AMD FG DLL
comes from the SDK. No binary from the input ZIP is installed or executed.

Use `./build.sh` for the interactive menu or `./build.sh status` for output
paths. You can save the tool paths and `FG_ZIP` in the ignored
`.local/release.json` using the same keys. An optional `mirror` key can point
to a separate absolute directory named `latest`. Move legacy output folders
aside before the first combined build. The builder only replaces packages
it can verify.

The result is `release/metal-fsr4-macos-arm64.zip`. Its README, notices and
manifest accompany these 11 regular runtime files.

```text
lib/
  metal-fsr4.dylib
  wine/
    aarch64-windows/
      amd_fidelityfx_loader_dx12.dll
      amd_fidelityfx_upscaler_dx12.dll
      amd_fidelityfx_framegeneration_dx12.dll
    x86_64-windows/
      amd_fidelityfx_loader_dx12.dll
      amd_fidelityfx_upscaler_dx12.dll
      amd_fidelityfx_framegeneration_dx12.dll
    fg-4.0.2/
      amdxc64.dll
      amd_fidelityfx_framegeneration_dx12.dll
      dxgi.dll
      metal-fg.dylib
```

Both Wine architecture directories contain x64 PE adapters for translated
Windows games. The FG DLL under `fg-4.0.2/` is the original AMD provider.
Keep each copy in its own directory. Verification checks the file inventory,
DLL roles, embedded data, manifest hashes and ZIP contents. It does not
measure gameplay or frame generation.

## Direct launch

Follow the [installation guide](install.md) first. Use a Wine runtime with
the FidelityFX and DXGI patches, the combined libraries and a working
D3DMetal configuration. The [terminal packaging patch](../patches/SUPPORTED_VERSIONS.md)
can select a bundled D3DMetal automatically. These variables select the effects for one launch.

```sh
export WINEPREFIX=/path/to/prefix
wine_root=/path/to/wine-runtime
game_dir=/path/to/game
Enabled_Metal_FSR4=1 Enabled_Metal_FG=1 "$wine_root/bin/wine" "$game_dir/game.exe"
```

When launching a Windows client, quit it first and substitute its executable
for the game. The child process must inherit the environment. The switches
request effects for games that use FidelityFX DX12. They cannot add a missing
game integration.

### Legacy direct launch

For an older runtime with the DXGI hook and no automatic provider selection,
the optional Python helper can still stage explicit paths for a single game.

```sh
python3 -B tools/fsr4-env.py --package "$PWD/release" --game "$game_dir" --fg \
  -- "$wine_root/bin/wine" "$game_dir/game.exe"
```

The helper requests upscaling by default. Use `--fg` for both features or
`--fg-only` for FG with the game’s upscaler. To keep the game’s own FG,
omit both options and clear any inherited `Enabled_Metal_FG` setting.
Use `--check` to stage the environment without starting the game.

## AMD Frame Generation add-on

The combined build includes the former add-on. The [Wine patches](../patches/SUPPORTED_VERSIONS.md)
belong in the Wine source tree and are distributed separately from the ZIP.
The DXGI adapter reads both shader sets from `metal-fg.dylib`. No extra
shader directories or per-game executable lists are required.

See the [Grounded 2 test notes](grounded2.md) for the Unreal interpolation setting and the checks for game-controlled FG.
