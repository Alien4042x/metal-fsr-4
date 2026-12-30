# Metal FSR 4

[![Releases](https://img.shields.io/badge/GitHub-Releases-238636?logo=github&logoColor=white)](https://github.com/Alien4042x/metal-fsr-4/releases)
![macOS on Apple silicon](https://img.shields.io/badge/macOS-Apple%20silicon-222222?logo=apple)
[![C++ and Metal](https://img.shields.io/badge/code-C%2B%2B%20%2F%20Metal-00599C)](#build-from-source)
[![GPL-3.0-only](https://img.shields.io/badge/license-GPL--3.0--only-blue)](LICENSE)

Metal FSR 4 brings **FSR 4.1.2 Lite** upscaling and **AMD Frame Generation 4.0.2**
to Apple silicon through Wine and D3DMetal. You can use either feature
independently in compatible Direct3D 12 games that use FidelityFX.

**This is the last planned update to Metal FSR 4 Lite.** I’m stepping away
from development. Longer play sessions may reveal issues that the tests
missed. See the [changes and game test notes](CHANGELOG.md).

[Installation guide](docs/install.md) · [Wine support](patches/SUPPORTED_VERSIONS.md) · [Build guide](docs/build.md)

## Quick start

1. Start with a game that already runs through D3DMetal on a
   [patched Wine build](patches/SUPPORTED_VERSIONS.md). Use the same Wine
   runtime and prefix for the steps below.
2. If your runtime doesn't already include Metal FSR 4, merge the package's
   `lib/` directory into the Wine runtime root. Keep the system DXGI in
   place and leave the game directory untouched.
3. For FG 4.0.2, set the prefix to **Windows 11 (build 22000 or newer)**.
   Fully quit Windows Steam before changing this setting. Windows 10
   build 19045 supports Lite upscaling.
4. In Hedera, select **AMD FSR 4** for upscaling. Choose **Game default**
   to keep the game's frame generation setting or **AMD Frame Generation**
   to request FG 4.0.2. You can also [launch from a terminal](#launch-from-a-terminal).
5. Select AMD FSR in the game. If the game provides its own AMD frame
   generation option, turn it on to use that path.

## Launch from a terminal

With the matching Wine runtime on your `PATH` and the game's `WINEPREFIX`
selected, choose one command.

```sh
# Lite upscaling with the game's own frame generation setting
Enabled_Metal_FSR4=1 Enabled_Metal_FG=0 wine "/path/to/game.exe"

# Lite upscaling with AMD Frame Generation 4.0.2 requested
Enabled_Metal_FSR4=1 Enabled_Metal_FG=1 wine "/path/to/game.exe"
```

| `Enabled_Metal_FSR4` | `Enabled_Metal_FG` | Upscaling | Frame generation |
|---|---|---|---|
| 0 | 0 | Game default | Game default |
| 1 | 0 | Lite | Game default |
| 0 | 1 | Game default | AMD FG 4.0.2 |
| 1 | 1 | Lite | AMD FG 4.0.2 |

A value of `0` leaves that feature under the game's control, including any
in-game Off setting. For a Windows launcher, quit it first and use its
executable in the command. The game must inherit the environment variables.
See [Direct launch](docs/build.md#direct-launch) for explicit runtime paths.

## Compatibility

**Upscaling** supports Quality, Balanced, Performance and Ultra Performance
at even output dimensions up to 3840 × 2160. Games can vary the input size
per frame when they request dynamic resolution. Lite accepts standard and
reversed depth, with or without sharpening. Fixed Native AA uses the game's
upscaler. Lite ignores reactive and transparency masks. See the
[supported texture formats and render sizes](docs/install.md#display-and-render-sizes).

With Lite enabled, compatible FSR 3.1.x requests upgrade by default unless
a profile overrides this behavior. Set `METAL_FSR4_UPGRADE31=0` to preserve
explicit 3.1 requests. The game's menu may still display the original version.

**Frame generation** supports even output dimensions from 1280 × 720 to
3840 × 2160. The game determines which path is available.

- **Game-controlled FG** requires a compatible generation callback and
  current camera data. Games that dispatch interpolation themselves
  without this callback keep their own FG.
- **Automatic DXGI capture** can work without an in-game FG option. Wine
  must detect a compatible renderer before it creates the swapchain.
  The adapter needs camera data and a clean scene before the HUD is drawn.
  Rapid changes in render size can pause interpolation until the input
  stabilizes. See [FG requirements](docs/install.md#frame-generation).

If mouse input feels delayed or motion becomes uneven, restart with
`Enabled_Metal_FG=0` and disable FG in the game to test upscaling alone.

## Build from source

The [Lite importer](experimental/fsr412/lite.py) extracts the `FSR4L-i8`
weights from AMD FSR SDK 2.4.0. At runtime, Wine passes the game's color,
depth and motion vectors to the Metal upscaler. The
[FG bridge](src/dxgi/native_fg_graph.hpp) and
[DXGI adapter](src/dxgi/game_adapter.hpp) handle the two presentation paths.

The [build guide](docs/build.md) covers the toolchain, the separate archive
of translated FG shaders, compilation and verification.

## License

The project's original code is licensed under [GPL-3.0-only](LICENSE).
See [third-party notices](licenses/THIRD-PARTY-NOTICES.txt) for AMD,
Apple MLX, SPIRV-Cross, LLVM and MinGW-w64.
