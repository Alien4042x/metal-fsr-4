# Metal FSR 4 for macOS

This package contains FSR 4.1.2 Lite and AMD Frame Generation 4.0.2 for
Direct3D 12 games on Apple silicon with D3DMetal.

## Display and render sizes

Lite supports even output dimensions up to 3840 × 2160, including 1080p,
1440p and ultrawide 3440 × 1440. Fixed presets include Quality, Balanced,
Performance and Ultra Performance. Sharpening is optional. Games that set
the FidelityFX dynamic resolution flag can vary the input from approximately
one third to full size on each axis while preserving the aspect ratio.
Changing the display size or switching between the two models resets history.

Lite accepts standard and reversed depth. The Windows adapter expects
single-sample 2D textures with one mip level. The formats below are DXGI
resource formats.

| Resource | Accepted formats |
|---|---|
| Color | R16G16B16A16_FLOAT or R11G11B10_FLOAT |
| Depth | R24G8_TYPELESS, R32G8X24_TYPELESS with a four-byte R32_TYPELESS depth plane, or R32_FLOAT |
| Motion at render resolution | R16G16_FLOAT |
| Exposure | R16_FLOAT, R32_FLOAT, R32G32B32A32_FLOAT or omitted for unit exposure |
| Output | R16G16B16A16_FLOAT |

Use the same depth and exposure layouts throughout a context, including
whether an exposure texture is present. The adapter checks copy footprints
and memory limits before recording. Fixed Native AA, unsupported sizes and
incompatible inputs stay with the original provider. A dynamic input can
temporarily reach full size. Lite does not use reactive or transparency
masks. Replace the Windows adapters and macOS libraries together.

If the graphics queue rejects the input synchronization marker, Lite retries
the marker once on a live device and then switches to the original upscaler.
If both attempts fail, the current frame may retain the previous color.
Submitted commands are never replayed.

## Frame generation

Metal FG 4.0.2 accepts even widths from 1280 to 3840 and even heights
from 720 to 2160. Outside these bounds, games keep their own FG path.
Update the Windows adapters, private DXGI and Metal libraries together.
Only one Metal FG graph can be active at a time. After a successful drain
and release, a new window can acquire the graph on the same device.

- A game with its own FidelityFX swapchain must supply a compatible
  generation callback and camera data. The game controls render size,
  HUD composition and presentation.
- Automatic DXGI capture needs a recognized camera buffer, a clean scene
  before the HUD, reversed depth with finite bounds, and motion vectors
  at render resolution without jitter cancellation. It accepts render
  sizes from Ultra Performance through Quality. Dynamic inputs must stay
  within that range. Repeated changes can suspend interpolation until the
  input stabilizes. Changing the swapchain's output size or format suspends
  interpolation until the original settings return or the game creates a
  new swapchain. If validation of a private recording fails before it is
  handed to the SDK, the game keeps presenting originals with interpolation
  disabled for that session. Device loss can still require a restart.

**AMD Frame Generation 4.0.2 requires Windows 11 (build 22000 or newer)**
in the game's Wine bottle. Windows 10 (build 19045) supports FSR 4.1.2 Lite
upscaling, but the game may keep its own frame generation or run without
FG. If you use Windows Steam, fully quit it before changing the bottle's
Windows version, then restart it.

## Install

1. Use a compatible Wine build with the [FidelityFX and DXGI patches](https://github.com/Alien4042x/metal-fsr-4/tree/main/patches).
   The ZIP contains the runtime libraries only. Keep the existing Wine and
   game DLLs backed up before updating an installation.
2. Merge the supplied `lib/` into the Wine runtime root, keeping the
   directory structure. Leave the system DXGI in place. The private DXGI
   and AMD provider belong in `lib/wine/fg-4.0.2/`. The similarly named
   DLLs in both Windows directories are Wine adapters.
3. Configure Wine for D3DMetal. Use the same Wine executable and prefix
   that already run the game. Automatic selection requires both the new
   Wine build and the matching adapters in this package.

## Enable

Choose one command before starting the game or its Windows launcher.
Quit any running client first. Its existing process keeps its earlier
environment.

```sh
# Keep the game's own FG setting, including Off
Enabled_Metal_FSR4=1 Enabled_Metal_FG=0 wine "/path/to/game.exe"

# Request AMD FG 4.0.2 on compatible games
Enabled_Metal_FSR4=1 Enabled_Metal_FG=1 wine "/path/to/game.exe"
```

Wine selects the adapters when the game opens its DX12 FidelityFX DLLs.
The adapters keep private copies of the original providers under
`%LOCALAPPDATA%\.hedera-fsr4` in the prefix. The game's files stay in place.
No Python helper is required.

Set either switch to `0` to leave that feature to the game. Select AMD FSR
in the game. Compatible 3.1.x requests are upgraded by default. If the game
controls AMD frame generation, enable it in the game as well. Games that
dispatch interpolation without a generation callback keep their own FG.
Wine checks the renderer’s imports automatically. Generating frames without
a game request also requires compatible camera data and a scene captured
before the HUD. If motion becomes uneven, set `Enabled_Metal_FG=0` and
restart the game. You can keep the upscaler enabled.
