# Metal FSR 4 for macOS

This package contains FSR 4.1.2 Lite and AMD Frame Generation 4.0.2 for
Direct3D 12 games on Apple silicon with D3DMetal. Both effects currently
require 3440 × 1440 output. For FSR 4.1.2 Lite, use a fixed Quality,
Balanced, Performance or Ultra Performance preset with compatible inputs.
Sharpening is optional with matching updated libraries. Dynamic resolution
and Native AA keep the original upscaler.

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
