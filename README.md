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
   Metal and returns the output to the game. Both macOS libraries carry
   their own shaders and model data.
3. **Generate and present.** The [FG bridge](src/dxgi/native_fg_graph.hpp)
   runs the AMD neural passes in Metal. Games with their own AMD FG keep
   control of presentation. For compatible renderers without a game FG
   request, the [DXGI adapter](src/dxgi/game_adapter.hpp) captures the scene
   before the HUD and schedules both outputs.

## Quick start

The [combined build](docs/build.md) produces a single ZIP with FSR 4.1.2 Lite
and AMD Frame Generation 4.0.2. Older upscaler-only downloads lack the
`lib/wine/fg-4.0.2/` directory.

**This build requires 3440 × 1440 output.** Choose Quality, Balanced,
Performance or Ultra Performance with a fixed render scale. The FSR 4.1.2
Lite path accepts compatible inputs with or without sharpening. Dynamic
resolution and Native AA use the game's original provider.

**AMD Frame Generation 4.0.2 requires Windows 11 (build 22000 or newer)**
in the game's Wine bottle. Windows 10 (build 19045) supports FSR 4.1.2 Lite
upscaling, but the game may keep its own frame generation or run without
FG. If you use Windows Steam, fully quit it before changing the bottle's
Windows version, then restart it.

1. Follow the [installation guide](docs/install.md) to merge `lib/` into a
   compatible Wine runtime with D3DMetal. Keep the system DXGI in place.
2. Select AMD FSR 4 in the launcher or [start Wine directly](docs/build.md#direct-launch).
3. Select AMD FSR in the game.

**Frame generation is a separate choice.** To keep a game's own AMD FG,
choose **Game default** for Frame Generation in Hedera and enable FG in the
game. FSR 4.1.2 upscaling works independently. Choose **AMD Frame Generation**
to request FG 4.0.2. In games without an FG option, this requires a compatible
renderer, camera data and a scene captured before the HUD.

## Choosing the providers

With [patched Wine](patches/SUPPORTED_VERSIONS.md), the matching libraries
and D3DMetal already configured, start the game directly from a terminal.

```sh
# FSR 4.1.2 with the game's own frame generation settings
Enabled_Metal_FSR4=1 Enabled_Metal_FG=0 wine "/path/to/game.exe"

# FSR 4.1.2 with AMD FG 4.0.2 requested
Enabled_Metal_FSR4=1 Enabled_Metal_FG=1 wine "/path/to/game.exe"
```

You can also start a Windows launcher this way if it passes its environment
to the game. Fully quit the launcher first. Wine selects the adapters when
the game loads its DX12 FidelityFX DLLs. No Python wrapper or game folder
edits are needed.

| `Enabled_Metal_FSR4` | `Enabled_Metal_FG` | Requested upscaler | Requested frame generation |
|---|---|---|---|
| 0 | 0 | Game | Game |
| 1 | 0 | FSR 4.1.2 | Game |
| 0 | 1 | Game | AMD FG 4.0.2 |
| 1 | 1 | FSR 4.1.2 | AMD FG 4.0.2 |

“Game” preserves the game's own settings, including Off. Each switch is
independent. If the game controls AMD FG, enable it in the game menu.
Games that dispatch interpolation themselves without a generation callback
keep their own FG, even with both switches set. The upscaler can still run.
Wine checks the renderer’s imports, without a list of game names.

With `Enabled_Metal_FSR4=1`, compatible FSR 3.1.x requests are upgraded
by default unless an existing profile overrides this. Set
`METAL_FSR4_UPGRADE31=0` to keep explicit 3.1 requests on the original
provider. The game's menu labels may stay the same.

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

The [Cube test](experimental/fg402/native_cube.py) verified FG 4.0.2 with
AMD swapchains 3.1.6 and 3.1.7, including a test that loads the AMD
libraries at runtime. Games using this path must supply a compatible
generation callback and current camera data.
Games that record interpolation themselves keep their original FG.

For games without their own FG, the [Wine patch](patches/SUPPORTED_VERSIONS.md)
can select the adapter when the renderer or an early graphics plugin first
requests DXGI. This path needs a recognized camera buffer and a clean scene
before the HUD. It cannot take over an existing DXGI swapchain.

## License

The original project code is licensed under [GPL-3.0-only](LICENSE).
The release includes notices for AMD, Apple MLX, SPIRV-Cross, and the
LLVM and MinGW-w64 runtime code linked into the Windows adapter.
[Third-party notices](licenses/THIRD-PARTY-NOTICES.txt)
