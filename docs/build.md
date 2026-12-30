# Build Metal FSR 4

Build on Apple silicon with Xcode, Python 3.10 or later, the target Wine
runtime’s `winebuild` and [LLVM-MinGW for macOS](https://github.com/mstorsjo/llvm-mingw/releases).
Extract the toolchain to `~/llvm-mingw` or set `MINGW_CXX` to its
`bin/x86_64-w64-mingw32-clang++`. Use the [pinned SPIRV-Cross revision](https://github.com/KhronosGroup/SPIRV-Cross/tree/41c2648c7d1d45b9c97922af2f6ad75e26802c29).

The build runs the extracted Lite library on Metal before replacing local
packages. The GPU check requires NumPy. It tries the build interpreter and
then `/usr/bin/python3`. Set `FSR_TEST_PYTHON` to an absolute Python path
to select a different interpreter.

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

The build tests nine output sizes, sharpening, reset and temporal history with
changing render sizes. At 1280 × 720 it compares 36 combinations of color,
depth, exposure and depth orientation with different motion on either side
of a depth edge. A deliberately incorrect orientation must change the result.
An 18-frame sequence changes exposure, pre-exposure and active render size
in all three exposure formats. It checks equivalent gains and includes
controls for gain, pre-exposure and history.
`./build.sh verify` checks package integrity and
rejects the older fixed-resolution graph, the old FG bridge and Windows
adapters missing the display-aware entry point without executing a library.
The combined manifest carries integration revision 2 independently of the
AMD provider versions. Pin its SHA-256 when selecting an exact Hedera build.
For a separate Windows client check in a temporary Wine prefix, run
`python3 -B experimental/fsr412/verify_wine_extents.py --runtime /path/to/development-wine --zip release/metal-fsr4-macos-arm64.zip`.
Use `--package /path/to/unpacked-directory` instead of `--zip` to test the
exact loader and library from a staged manifest before archiving.
To test a development library alone, replace the last two arguments
with `--library /path/to/metal-fsr4.dylib`. This compiles the loader from
source. The 1080p test starts with automatic Wine selection and no requested
provider version. Further cases select the adapter explicitly and check version
queries, frame readback, recovery from injected failures and fixed Native AA
fallback. Frame generation requires separate testing.
The Wine test rejects the input marker once and twice, and rejects the
completion marker including a failed retry during restart. It checks the
continuation and the selected provider on the same device after restart.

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

The builder runs CPU checks for supported display and render sizes, camera
history, and the 4.0.2 dispatch schedule. The two GPU tests below use the
local Cube inputs in `.local/fg401/inputs.json` and temporary Wine prefixes.
Set `CANDIDATE` to a directory with the Windows loader, FG forwarder,
private DXGI, patched ntdll and both Metal libraries. Place the matrix
adapter and the original AMD provider in `$CANDIDATE/fg-4.0.2/`. Set
`RUNTIME` to a compatible development Wine tree. An absent pair directory
or omitted Metal libraries default to the local release. A partial pair
is rejected. Check sources and hashes in the JSON results.

```sh
python3 -B experimental/fg402/native_cube.py --candidate "$CANDIDATE" \
  --runtime "$RUNTIME" --case 11 --size 1920x1080 --render-size 960x540
python3 -B experimental/fg402/profile_fg_test.py --candidate "$CANDIDATE" \
  --runtime "$RUNTIME" --case 01 --size 3840x2160 --pixels /usr/bin/python3
python3 -B experimental/fg402/profile_fg_test.py --candidate "$CANDIDATE" \
  --runtime "$RUNTIME" --case 11 --size 3440x1440 --switch-presets
python3 -B experimental/fg402/profile_fg_test.py --candidate "$CANDIDATE" \
  --runtime "$RUNTIME" --case 11 --size 1920x1080 --dynamic-resolution --pixels /usr/bin/python3
python3 -B experimental/fg402/window_fg_test.py --candidate "$CANDIDATE" \
  --runtime "$RUNTIME" --size 1920x1080
for fault in prepare ordinary identity early; do
  python3 -B experimental/fg402/fallback_fg_test.py --candidate "$CANDIDATE" \
    --runtime "$RUNTIME" --fault "$fault" || exit 1
done
```

Case 11 uses Lite with FG. Case 01 keeps the original upscaler with FG.
The first fixture checks a game-owned callback. The second checks DXGI
capture, the moving camera and HUD separation. The optional `--pixels`
interpreter needs NumPy. It compares three RGB images before presentation
and rejects incorrect sizes, black frames and repeated frames. This does
not measure visible smoothness or image quality in a game.
With `--switch-presets`, the test recreates the upscaler every eight frames
while keeping one swapchain and FG context. It checks Performance, Ultra
Performance, Quality, Balanced and Performance again. This tests preset
changes separately from per-frame dynamic resolution in one upscaler context.
Use `--capture-phase 0` through `--capture-phase 4` with `--switch-presets`
and `--pixels` for one readback per run. The dynamic test checks a 24-frame
sequence including an original-only interval and resumption. The window
test releases two splash swapchains and checks separate presentation logs
for two successive rendering windows on the same device.
The last fixture compiles a private DXGI with an injected error. It checks
that originals and Lite upscaling continue, interpolation stops, and the SDK
receives a zero generation count on a rejected recording.

See the [Grounded 2 test notes](grounded2.md) for the Unreal interpolation setting and the checks for game-controlled FG.
