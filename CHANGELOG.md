# Metal FSR 4 Lite

## Final planned update

### Changes

- Lite now handles more input formats, standard and reversed depth, variable
  exposure and dynamic render sizes. Fixed Native AA uses the game’s upscaler.
- Frame generation can resume after the game replaces its window. During
  rapid changes in render size, the game can show original frames until
  interpolation has a stable pair again.
- The runtime checks for unsupported inputs and some GPU failures so it
  can fall back to the game’s own implementation when possible.

### Game tests

These runs used Wine 12.0-rc3, D3DMetal and a 3440 × 1440 display.
The [build guide](docs/build.md) describes separate tests at other resolutions.

| Game | What we observed |
|---|---|
| Kingdom Come: Deliverance II | Lite and Metal FG 4.0.2 ran together. The game supplied 14,862 frames and FG added 1,710. DXGI confirmed the combined total. Generation paused for about 15 seconds and resumed on its own. The cause is unclear. |
| Deathground | Lite ran at 2294 × 961 and 1147 × 480. Gameplay felt smooth. The FG library loaded, but the log did not confirm generated frames. One restart failed before upscaling began. A fresh launch succeeded. |
| Grounded 2 | Lite ran in Ultra Performance. The game used its own AMD frame generation. Its presentation callbacks reported both original and generated frames. See the [game settings and foliage notes](docs/grounded2.md). |

These were short tests. They do not establish stability over a full playthrough.
