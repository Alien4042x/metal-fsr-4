# Metal FSR 4

[![Download 1.0.0](https://img.shields.io/badge/download-1.0.0-238636?logo=github&logoColor=white)](https://github.com/Alien4042x/metal-fsr-4/releases)
![macOS on Apple silicon](https://img.shields.io/badge/macOS-Apple%20silicon-222222?logo=apple)
[![C++ and Metal](https://img.shields.io/badge/code-C%2B%2B%20%2F%20Metal-00599C)](#build-from-source)
[![GPL-3.0-only](https://img.shields.io/badge/license-GPL--3.0--only-blue)](LICENSE)

Metal FSR 4 runs AMD’s neural upscaling and frame generation for Direct3D 12
games through Wine and D3DMetal on Apple silicon. AMD supplies the models and
algorithms. This project translates the shaders, runs them in Metal compute
kernels and connects them to a game’s render loop.

## How a frame gets to the screen

1. **Build the upscaler.** The [importer](experimental/fsr412/lite.py) extracts
   the `FSR4L-i8` weights and translates selected shaders from the pinned AMD
   SDK 2.4.0 DLLs. Its [SDK table](experimental/fsr412/sdk240.py) lives in this
   repository.
2. **Upscale in Wine.** A Windows FidelityFX DLL receives the game’s color,
   depth and motion vectors. The D3D12 bridge passes them to an ARM64 macOS
   library through Wine’s Unixlib interface. The library runs the upscaler in
   Metal and returns the output to the game. With `--embed-assets`, the macOS
   library carries its own shaders, weights and graph, so the upscaler ships
   as one `lib/` directory.
3. **Generate and present.** In the tested frame generation setup, the
   [DXGI bridge](src/dxgi/game_adapter.hpp) captures the scene before the HUD
   and reads the game’s current camera. AMD Frame Generation produces an
   intermediate frame and the bridge schedules both outputs.

## Quick start

Copy the supplied `lib/` directory to
`~/Library/Application Support/Hedera/Runtimes/MetalFSR4/lib`.
In a Hedera build with the **Upscaler** setting, choose **AMD FSR 4** for
the game or its bottle, save the profile, then launch the game normally.
Hedera sets the DLL override and library path for supported direct EXE
launches with D3DMetal. Enable FSR in the game's graphics settings.

The release package contains the FSR 4.1.2 Lite upscaler for supported FSR
profiles at 3440 × 1440. AMD FG 4.0.2 was tested separately on M4 Pro and
requires its own DXGI integration.

## Upgrading a game's FSR 3.1

With the FidelityFX adapter loaded, `Enabled_Metal_FSR4=1` enables the FSR 4
provider. `METAL_FSR4_UPGRADE31=1` also lets it handle compatible requests
that explicitly target FSR 3.1. Use both flags when upgrading a game's
existing FSR 3.1 option. The game can keep its original menu label.

Unsupported inputs fall back to the original AMD provider. A game without a
compatible Direct3D 12 FidelityFX upscaling call needs a separate integration.
Frame generation is enabled separately.

## Known issues

- Camera movement can feel slightly delayed when turning with the mouse,
  especially in busy scenes.
- In recent gameplay checks, some scenes ran about 5 FPS slower than with
  FSR 3.1 upscaling or FG 3.1.6. Results vary by game and settings.

## Build from source

The source build uses the pinned AMD FSR SDK 2.4.0 and compiles the Windows
adapter with LLVM-MinGW.
[Build guide](docs/build.md) · [LLVM-MinGW releases](https://github.com/mstorsjo/llvm-mingw/releases)

## AMD Frame Generation

The optional KCD2 add-on pairs AMD FG 4.0.2 with FSR 4.1.2. Both FG shader
sets ship inside `metal-fg.dylib`. The add-on needs Hedera's
process-scoped DXGI patch and a per-game launch profile. The ZIP README
lists the environment variables for Steam and the game.
[FG build instructions](docs/build.md#amd-frame-generation-add-on)

## License

The original project code is licensed under [GPL-3.0-only](LICENSE).
The release includes notices for AMD, Apple MLX, SPIRV-Cross, and the
LLVM and MinGW-w64 runtime code linked into the Windows adapter.
[Third-party notices](licenses/THIRD-PARTY-NOTICES.txt)
