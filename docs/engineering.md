# Metal FSR 4 engineering notes

[Project overview](../README.md) · [KCD2 results](#sdk-240-in-kcd2) · [Known issues](#known-issues) · [Roadmap](#roadmap) · [SDK tests](#sdk-240-in-cube) · [Standard build](#standard-build-402)

Run shell commands from the repository root. Older measurements retain their
original model, provider and pacing settings for comparison.

## SDK 2.4.0 in KCD2

The [Steam launcher](../experimental/fg402/kcd_launch.py) uses the same package as
the 16-block [cached camera test](../experimental/fg402/upload_gap.py). It checks
the Cube logs, hash of the staged DXGI library, provider, translated shaders,
loader and Metal library before launch. The package uses the world camera,
early recording, latency mode 4, the Metal completion event and default AMD
pacing. Apple HUD logging is enabled.

### Results on M4 Pro

These windows come from a single KCD2 session at 3440 × 1440 on Performance
(1720 × 720 input). They show different workloads. The percentiles and counts
of intervals above 33.33 ms use samples reported by the Apple HUD.

| Window | Original FPS | Apple HUD FPS | Generated / originals | p95 interval | Long intervals / HUD samples |
| --- | ---: | ---: | ---: | ---: | ---: |
| Initial movement, 12.4 s | 28.49 | 57.18 | 354 / 354 | 22.22 ms | 2 / 633 |
| Town, 11.3 s | 25.13 | 50.23 | 285 / 285 | 23.81 ms | 2 / 559 |
| Walking, 24.0 s | 25.73 | 51.46 | 618 / 618 | 22.22 ms | 1 / 1,198 |
| Menu, 20.4 s | 26.04 | 52.10 | 531 / 531 | 20.52 ms | 2 / 1,050 |

Across the complete logged rows, 6,890 of 6,891 inputs in AMD 4.0.2 mode
had a generated frame. The first input lacked a HUD-free capture. Three
separate history reset bursts held interpolation for another 268 originals.
There were no logged `upload_gap` errors. The player reported smoother motion
and noticeable mouse delay. During the 24-second walk the median sampled wait
inside `Present` was 15.97 ms. This can overlap GPU work. It does not measure
the physical mouse-to-display delay.

### Running the game test

Follow the [4.1.2 setup](#testing-412-lite-in-kcd2), [SDK comparison build](#sdk-240-in-cube)
and [Metal preparation steps](#overlapping-metal-preparation-and-cube-rendering).
Build `upload.dll` and run `camstress1` as described in the
[camera test](#kcd2-world-camera-and-input-pacing). Use fresh names and keep
the raw Cube run directory. The 4.0.1 comparison provider is a separate
[local input](#amd-ml-frame-generation-401-probe).

Start with Windows Steam closed. The launcher temporarily sets Wine’s
per-game Windows version to Windows 11 for startup and restores the empty
version setting afterward. It stops if it finds an existing override.

```sh
export WF_KCD_BOTTLE=/absolute/path/to/steam-prefix
launcher=experimental/fg402/kcd_launch.py
run=town1
python3 -B "$launcher" check "$run" --cube camstress1
python3 -B "$launcher" steam "$run" --cube camstress1
# Wait for Steam to sign in.
python3 -B "$launcher" game "$run" --cube camstress1
# After a continuous 20-second gameplay window
python3 -B experimental/fg401/game/measure.py ".local/hud-probe/kcd2-fg401/runs/$run" --seconds 20 --require-async
```

The commands below also document older experimental configurations.
The `experimental/fsr412/kcd.py` launcher is the 4.0.1 control.

## Earlier KCD2 results with FG 4.0.1

On an **M4 Pro**, the game produced **29.21 original frames/s** and the
Apple Metal HUD reported **58.42 FPS** with frame generation. The HUD
includes intermediate frames. Neither counter measures how quickly the
camera responds to the mouse.

Both runs used Wine, D3DMetal, Performance mode (1720 × 720 to 3440 × 1440)
and asynchronous AMD FG 4.0.1. Each row covers about 60 seconds of gameplay.

| Upscaler | Original FPS | DXGI outputs/s | Apple HUD FPS | HUD coverage |
| --- | ---: | ---: | ---: | ---: |
| 4.0.2, network capped at 1720 × 720 | 27.38 | 54.76 | 55.83 | 92.4% |
| 4.1.2 Lite, network at 3440 × 1440 | 29.21 | 58.41 | 58.42 | 99.2% |

The Lite run used RCAS sharpness 0.7. Every one of the 1,753 original frames
had a pre-HUD capture and a completed intermediate frame. Both DXGI counters
advanced by 3,506. Camera motion differed between runs, so the table cannot
isolate the performance gain from changing the upscaler.

Across 29 samples, median GPU time for upscaling was **7.53 ms**. The Metal
work in FG took **14.37 ms** within a **21.42 ms** median from FG submission
to completion. Upscaling and FG overlap. Adding these times would overstate
the cost per frame. See the [measurement code](../experimental/fg401/game/measure.py).

### KCD2 with HUD correction

The tested configuration combines FSR 4.1.2 Lite (`FSR4L-i8`), asynchronous
AMD FG 4.0.1, the [pre-UI correction](../experimental/fg401/game/ui_reference.hpp)
and normal AMD pacing. The additional wait at the end of Present is off.
On the M4 Pro, a 30.23 s Performance interval produced 885 originals and
885 intermediate frames. DXGI measured 58.56 outputs/s and the Apple HUD
measured 58.59 FPS with 96.7% coverage. In a separate 7.12 s turn the
counts were 209 + 209, with 58.70 outputs/s and 58.69 FPS on the HUD.
Both intervals had a median HUD interval of 16.67 ms and a 95th percentile
of 22.22 ms. These are short samples and do not measure input latency.

## Known issues

- **Camera buffer eviction in earlier builds.** In the SDK 2.4.0 game
  trial with FG 4.0.2 and FSR 4.1.2 Lite, the camera observer reported
  `upload_gap` when the current CBV had no matching upload buffer in its
  cache. A 12.29 s Performance interval contained
  578 originals, 189 generated frames and 122 interruptions. Apple HUD
  averaged 60.92 FPS with a 33.34 ms 95th percentile across 552 measured
  intervals. The stutter prevented a reliable mouse response comparison.
  The [camera test](#kcd2-world-camera-and-input-pacing) now reproduces
  and fixes one cause in Cube. The [game retest](#sdk-240-in-kcd2) recorded no further `upload_gap` errors.
- **Mouse stutter during longer sessions.** Camera movement can become uneven
  while the FPS counter stays high. The player reported smoother motion after
  closing the map. Across 600 original frames on each side of one transition,
  the median interval between sampled game presentations fell from 37.0 to 34.6 ms.
  The 95th percentile fell from 42.3 to 35.6 ms and the longest gap from
  55.4 to 37.9 ms. These timings do not measure mouse-to-display latency.
- **Map zoom and history resets.** KCD2 can repeatedly invalidate camera
  history while the map is open. The 4.0.1 proxy now pauses interpolation
  during bursts and keeps upscaling the original frames. The player reported
  stable zoom on two visits, including after a manual zoom. The proxy still
  switched back to FG four times during the first visit and 16 times during
  the second. The original cause of the zoom is still unconfirmed.
- **Dark outlines and ghosting.** The player reported that the black speckles
  disappeared with HUD correction. A tower still showed a double edge in an
  intermediate frame. That run used the stationary `static-test` camera.
  The player also reported more input delay when looking at crowds in town.
  The game does not log the point when it samples the mouse.
- **HUD and game compatibility.** The capture depends on how the game submits
  its UI. The test scene preserved the HUD panel's RGB values, but the
  generated frame's alpha differed from both originals. Its effect on final
  composition is still unknown. Other games need separate validation.
- **Slow first launch.** Compiling the FG pipelines took about a minute in
  the initial cold test. The timing table excludes startup.

## Roadmap

1. **Reproduce the slowdown.** Record input, field of view, reset reasons,
   FG completion and presentation times through a long session. Compare
   opening the map with staying in the same scene for the same duration.
2. **Trace residual ghosting.** Validate the game's camera vectors against
   the matching frame and check newly exposed background at object edges.
   Keep the HUD correction constant when comparing camera inputs.
3. **Improve response and frame pacing.** [Early recording in DXGI](#early-fg-recording-in-dxgi)
   reduced typical Cube stop latency. The [overlap trial](#overlapping-metal-preparation-and-cube-rendering)
   improved heavy-load throughput but widened the longest gaps. The
   [adaptive DXGI test](#adaptive-dxgi-wakeup-in-cube) missed the 60 FPS goal.
   Profile GPU work under sustained load before changing the launcher.
   Reproduce the observed input delay in Cube and compare the age of the
   original frame at presentation under equivalent GPU load.
   Target 30–35 original FPS on the M4 Pro.
4. **Simplify setup.** Package the verified loader and native build together,
   add per-game and per-bottle selection for Lite, and test profile switches
   and fallback to the game's provider in more titles.

## Code layout

- `src/runtime/`: FidelityFX provider, model selection and Metal inference.
- `src/bridge/`: D3D12 resource transfer, command forwarding and synchronization.
- `src/dxgi/`: experimental presentation and frame-generation bridge.
- `src/shaders/`: Metal shader sources.
- `src/vendor/`: AMD SDK 2.4.0 Git submodule and a compatibility link for
  existing include paths. Third-party notices are in
  `licenses/THIRD-PARTY-NOTICES.txt`.
- [experimental/fsr412/](../experimental/fsr412/): Lite model import, Metal matrix
  kernels, image comparisons and the KCD2 launcher.
- [experimental/fg401/](../experimental/fg401/): shader translation, native passes,
  asynchronous game integration and timing probes.
- [experimental/fg402/](../experimental/fg402/) builds and compares the SDK 2.4.0
  Cube route with a separate 4.0.1 control. Its checked headers and binaries
  live under `.local/fg402`.
- [experimental/cube/](../experimental/cube/): controlled rendering and HUD tests.

Model assets, AMD/game binaries, logs, captured frames and local release packages
are excluded from Git.

## Testing 4.1.2 Lite in KCD2

The [importer](../experimental/fsr412/lite.py) checks AMD's Vulkan and DX12
upscaler DLLs and translates the selected shader modules to Metal. The
[matrix implementation](../experimental/fsr412/matrix.py) replaces four passes
in the ten-pass network. In the isolated test, all 16 RGBA16F outputs across
four profiles matched the direct translation byte for byte. Comparison with
a Radeon reference remains open.

Use Python 3.10+, NumPy, Xcode, LLVM-MinGW and the
[FG probe inputs](#amd-ml-frame-generation-401-probe). Initialize the pinned
SDK with `git submodule update --init src/vendor/FidelityFX-SDK` first.
Place these additional local inputs in `.local/fsr412/` and start with fresh
output directories. Keep existing sessions separate.

- `amd_fidelityfx_upscaler_vk.dll` and `amd_fidelityfx_upscaler_dx12.dll` from
  [AMD FSR SDK 2.4.0](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/tree/7539ae8b6568ad29ed78a753404351daf3b5cca7/Kits/FidelityFX/signedbin)
- [model.json](https://github.com/auz466/fsr4up-vk/blob/bef010431d775de1d07e1145d387798ecf84c47b/data/model.json)
  from fsr4up-vk, also the reference for profile selection and constant layout
- `spirv-cross` built from [SPIRV-Cross](https://github.com/KhronosGroup/SPIRV-Cross/tree/41c2648c7d1d45b9c97922af2f6ad75e26802c29)

```sh
m=experimental/fsr412
python3 -B "$m/lite.py"
python3 -B "$m/matrix.py" --out .local/fsr412/matrix
python3 -B "$m/build_cube.py"
python3 -B "$m/build_cube.py" --kcd
```

The [game launcher](../experimental/fsr412/kcd.py) also requires the local FG
test environment under `.local/fg401/`. It uses `inputs.json`, 78 reference
shaders, the 182 translated Metal passes for the `fast` configuration and a
local `tail/game-fast-v1.metalarc` cache. The game test uses a private DXGI
proxy and leaves the original game files in place. **Rebuild the loader and
DXGI proxy together.** Both must use the `WfFgBindQueueObserver` interface
for pre-HUD capture.

With those inputs prepared, build the FG libraries in an inactive workspace.
The following commands replace the local test binaries. Keep the matching
`async-check/warm.metalarc` for repeated runs of the same build.

```sh
sh experimental/fg401/game/build-native.sh
sh experimental/fg401/game/perf/build.sh
mkdir -p .local/fg401/async-check
WF_FG401_ASYNC_BUILD=1 sh experimental/fg401/game/build.sh .local/fg401/async-check/game.dll
```

With the same inputs, run `python3 -B experimental/fsr412/map_reset.py` to
check two reset bursts in a hidden Cube scene. The test checks the size of
the object in sampled originals, FG suspension and recovery, and DXGI counts.
In game logs, `VIEW` records camera resets requested by the game. A native
`KCD_LITE` reset can also follow a change of exposure or render size.
`original401` in `cadence.csv` marks the intentional pause in interpolation.

## SDK 2.4.0 in Cube

The [Cube runner](../experimental/fg402/compare_sdk.py) builds the scene, upscaler
loader and new DXGI proxy against the [pinned SDK 2.4.0 headers](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/tree/7539ae8b6568ad29ed78a753404351daf3b5cca7/Kits/FidelityFX).
The scene and loader each report upscaler header version `1001002`. Both FG
variants run the same 4.1.2 Lite INT8 model on Metal. The control keeps the
4.0.1 provider ID and ABI from the SDK 2.3.0 control.

The new path selects the SDK provider `f600000001000002` and verifies the
active FG context, 78 translated matrix shaders, a moving camera passed to
PrepareV2 and a clean scene before HUD composition. The private Wine prefix
uses a Windows 11 profile. Its [matrix adapter](../experimental/fg402/matrix_adapter.hpp)
exposes the FP8 operations handled by the translation path. No AMD driver
override is loaded for 4.0.2. The generation graph uses 182 Metal passes and
9 D3D12 passes after 5 preparation passes. One shared scratch buffer shrank
from 232,915,648 to 58,397,248 bytes. This figure covers only that buffer.

Both configurations reported swapchain 3.1.7. The
[driver-assisted pacing mode](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/blob/v2.4.0/Kits/FidelityFX/docs/techniques/frame-interpolation-swap-chain.md#driver-assisted-frame-pacing)
requires supported Radeon hardware and an Adrenalin driver. The M4 Pro
test uses the software presentation path.

| M4 Pro, heavier Cube workload | Original FPS | DXGI FPS | Median camera stop | 95th percentile stop |
| --- | ---: | ---: | ---: | ---: |
| FG 4.0.1 | 29.32 | 58.59 | 79.94 ms | 96.23 ms |
| FG 4.0.2 | 29.68 | 59.34 | 78.88 ms | 95.32 ms |

Eight hidden runs used the order ABBA then BAAB, with A selecting FG 4.0.1.
Each run generated 384 intermediate frames from 384 inputs at 1720 × 720
to 3440 × 1440, sharpness 0.7, pacing mode 3. Four blocks of 96 inputs
alternated 48 and 56 cloud steps. The table pools 688 observations per version
at 56 steps after dropping the first eight and last two inputs of each block.
The stop metric spans a scripted stop to the corresponding original DXGI
output. Physical mouse and scanout latency remain unmeasured. The FPS advantage
reversed between the two series. A repeatable speedup remains unproven.

For one fixed pair of inputs, both versions produced identical intermediate
RGBA bytes. The [D3D12 reference](../experimental/fg402/reference.py) also matched
every RGB pixel with all 191 generation passes running through D3DMetal,
including the translated matrix operations. This checks one Cube sample.
KCD2 motion and native Radeon output still need separate comparisons.

Use the existing Cube inputs, the 4.1.2 response-transfer native library,
the warm Metal archive and LLVM 15 (`LLVM_DIS`). Use fresh run names.
Build the translation cache only once. The last command checks the saved
inputs, presentation counts and camera samples before pooling the timings.

```sh
f=experimental/fg402
python3 -B "$f/versions.py" --fetch --dry-run
python3 -B "$f/shaders.py" --build
python3 -B "$f/compare_sdk.py" build
python3 -B "$f/compare_sdk.py" cap401 --capture --control
python3 -B "$f/compare_sdk.py" cap402 --capture
python3 -B "$f/reference.py" ref402 cap402
for run in a1 b1 b2 a2 b3 a3 a4 b4
do
  case "$run" in
    a*) python3 -B "$f/compare_sdk.py" "$run" --control --stress ;;
    b*) python3 -B "$f/compare_sdk.py" "$run" --stress ;;
  esac
done
python3 -B "$f/report.py" cap401 cap402 ref402 a1 b1 b2 a2 b3 a3 a4 b4
```

### Swapchain 3.1.7 and input timing in Cube

The [HWND query](../experimental/fg402/swapchain.hpp) returned exactly one
provider on this M4 Pro, `f65cdd1200c01007` (3.1.7). The active ID matched.
The swapchain had two buffers and reported maximum frame latency 1.
The SDK 2.4.0 header version, swapchain provider version and ML FG version
are separate. All runs below used FG 4.0.2 and Upscaling 4.1.2 Lite.

The [runner](../experimental/fg402/swap.py) can use the AMD waitable object
before sampling input. In one control it signaled 384 times, averaging
0.019 ms of waiting. Median outstanding DXGI outputs rose from two with
the timed policy to three with the waitable object alone. The tests keep
the default AMD pacing settings. The optional `set-a`, `set-b` and `fence`
controls did not establish a repeatable advantage.

Schedule A waits for the scene and HUD separately. Q queues both in order
and calls Present after submitting the HUD, keeping the fence before allocator
reuse. This change requires renderer cooperation. A DXGI proxy cannot move
a game's own call to Present earlier. Mode 3 limits CPU lead on a timer.
Mode 4 also checks the Metal FG completion signal and has a bounded timeout.
Both preserve the D3D12 and Metal resource dependencies.

| 56 cloud steps, M4 Pro | Original FPS | DXGI FPS | Sample to original | Median stop | Stop p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Paired blocks, A3 | 29.00 | 58.01 | 65.76 ms | 85.56 ms | 115.48 ms |
| Paired blocks, Q3 | 30.38 | 60.72 | 63.65 ms | 87.13 ms | 97.74 ms |
| Separate runs, A3 | 27.38 | 54.77 | 70.18 ms | 93.16 ms | 109.88 ms |
| Separate runs, Q4 | 27.16 | 54.33 | 62.14 ms | 82.35 ms | 106.20 ms |

Compare only within each pair of rows. The paired test used four runs
with 344 samples per method at 56 steps and 32 / 30 scripted stops.
The second test used eight runs in ABBA then BAAB order with 688 samples
per method and 73 / 70 stops. Q4 released early in 14 of 24 sampled
handoffs after warmup. That test changes both scheduling and input pacing.
All latencies end at the DXGI counter observation. The stop metric also
includes the interval before the next input sample. The five captured RGBA
buffers for one fixed pair, including the generated frame, matched across
A3, Q3 and Q4. Physical input, display latency and game behavior remain open.

Two separate [instrumented runs](../experimental/fg402/bridge_profile.py)
measured 10.89 ms (A3, default AMD settings) and 9.46 ms (Q3, set-a) from
scene completion to FG start. The interval after the HUD took 0.98 and
0.05 ms respectively. The upscaler itself took about 7.5 ms in both.
Those traces locate the wait but cannot isolate the effect of AMD tuning.

After the SDK Cube build above, use fresh names for each run.

```sh
f=experimental/fg402
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/swap.dll
python3 -B "$f/swap.py" capA3 --capture
python3 -B "$f/swap.py" capQ3 --method Q --capture
python3 -B "$f/swap.py" capQ4 --method Q --mode 4 --capture
python3 -B "$f/swap.py" mix1 --method AAQQ
python3 -B "$f/swap.py" mix2 --method QQAA
python3 -B "$f/swap.py" mix3 --method QQAA
python3 -B "$f/swap.py" mix4 --method AAQQ
python3 -B "$f/swap_report.py" --paired capA3 capQ3 mix1 mix2 mix3 mix4
for run in sa1 sb1 sb2 sa2 sb3 sa3 sa4 sb4
do
  case "$run" in
    sa*) python3 -B "$f/swap.py" "$run" ;;
    sb*) python3 -B "$f/swap.py" "$run" --method Q --mode 4 ;;
  esac
done
python3 -B "$f/swap_report.py" capA3 capQ4 sa1 sb1 sb2 sa2 sb3 sa3 sa4 sb4
```

### Early FG recording in DXGI

The [queue observer](../src/dxgi/fg_queue_observer.hpp) recognizes a separate
HUD submission ending in the present state. The [DXGI adapter](../src/dxgi/game_adapter.hpp)
then checks the current swapchain, frame and backbuffer. After a successful
ordinary callback, the [recorder](../experimental/fg401/game/early.hpp) can
query AMD for the current interpolation texture and command list. It records
the commands on the CPU while the GPU can still be drawing the HUD. The
SDK submits the list at the application's single real Present. This keeps
later overlay writes visible and preserves both Metal synchronization points.
If the previous worker is busy or the view resets, the normal callback handles
the frame. A failure after registering a list stops generation for that swapchain.

The shared asynchronous DXGI build accepts `METAL_FG_EARLY_RECORD=1`.
Combine it with `METAL_FG401_LATENCY=4` and `METAL_FG_HANDOFF=last` to
release the CPU pacing wait on completion of the final Metal group or the
deadline. The optional `first` control starts accepting input after the
first Metal group and sleeps during the initial part of the wait. These SDK 2.4.0
measurements cover only the hidden Cube on an M4 Pro.

| Eight runs, fixed renderer schedule A | Original FPS | DXGI FPS | Sample to original | Median stop | Stop p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 48 steps, timed wait | 27.82 | 55.52 | 69.28 ms | 87.90 ms | 109.53 ms |
| 48 steps, early recording + Metal | 28.95 | 57.77 | 58.17 ms | 75.52 ms | 94.95 ms |
| 56 steps, timed wait | 27.05 | 54.10 | 70.31 ms | 86.95 ms | 114.77 ms |
| 56 steps, early recording + Metal | 27.77 | 55.53 | 60.41 ms | 80.23 ms | 99.58 ms |

Both groups ran 1,536 inputs and 1,536 generated frames at Performance
1720 × 720 to 3440 × 1440, sharpness 0.7. DXGI prepared 1,528 of the
candidate lists early. All 24 sampled handoffs after warmup released before
the deadline. The first ABBA series reached 59.92 DXGI FPS at 56 steps
with the change. The BAAB repeat ran slower in both configurations.
The table pools both series, with 688 input samples per workload and
configuration. The 56-step medians use 72 and 69 scripted stops. All
latencies end at DXGI counter observation. Physical mouse and scanout
latency still need measurement.

In another four runs, both groups used the final Metal signal. At 56
steps, early recording alone changed FPS from 53.24 to 52.22, median
stop from 84.73 to 77.17 ms and stop p95 from 100.69 to 110.43 ms.
This does not establish a throughput gain from recording alone.
Five RGBA buffers for a fixed pair matched byte for byte. A second pair
matched when a test Present and a late UI rectangle were added after the
HUD. The rectangle reached both originals and the generated frame while
both clean inputs stayed clear. The invalid-camera test skipped exactly
one generation and then recovered.

After the SDK Cube build, run the [test](../experimental/fg402/early.py)
and [verification](../experimental/fg402/early_report.py) with new run names.

```sh
f=experimental/fg402
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/early.dll
python3 -B "$f/early.py" captureA --capture
python3 -B "$f/early.py" captureB --early --mode 4 --capture
for run in ea1 eb1 eb2 ea2 eb3 ea3 ea4 eb4
do
  case "$run" in
    ea*) python3 -B "$f/early.py" "$run" ;;
    eb*) python3 -B "$f/early.py" "$run" --early --mode 4 ;;
  esac
done
python3 -B "$f/early_report.py" captureA captureB ea1 eb1 eb2 ea2 eb3 ea3 ea4 eb4
python3 -B "$f/early.py" overlayA --capture --mode 4 --late-ui
python3 -B "$f/early.py" overlayB --capture --mode 4 --late-ui --early
python3 -B "$f/early.py" recovery --reject --early
```

For the isolated comparison, use mode 4 on both sides, enable early
recording only for B, and pass `--control-mode 4` to the report.

### Sustained Cube performance

The [long test](../experimental/fg402/sustain.py) repeats the 48 and 56 step
loads for 24 blocks of 96 inputs in one hidden process. Each block keeps
the same resolution, sharpness, camera trajectory and render order.
The test checks the upscaler context, resets, camera data, FG callbacks,
early submission, final DXGI counts and Metal timings. On macOS it samples
AGX counters once a second. The last flushed input locates each sample
approximately. Missing readings stay separate from zero readings.

On the M4 Pro, one run fell from 57.79 to 48.75 DXGI FPS at 56 steps.
The median scene and upscale interval grew from 19.57 to 23.26 ms, including
an increase in upscaler GPU time from 7.03 to 8.37 ms. Present grew from
13.24 to 15.75 ms. The queue stayed at a median of two pending outputs.
Another run recovered from 45.71 to 52.68 FPS in the same process.
Across five runs, each processed 2,304 originals and 2,304 generated
frames with one initial reset and one upscaler context. Higher WindowServer
GPU time coincided with lower FPS in the 12 heavy blocks of each run
(Pearson r from −0.70 to −0.97). The runs cannot isolate the cause of
the desktop load or quantify the effect of the Apple HUD.

With mode 4, `METAL_FG_HANDOFF=park` lets the CPU sleep on an event during
the initial part of the wait. The Metal completion counter, queue depth
and deadline still determine release. This is opt-in. The shorter deadline
is a Cube control only. In two runs, each 96-input block included all three
policies in rotating order. The table pools 528 interior inputs per policy
at 56 steps, discarding the first eight and last two inputs of every 32.

| CPU wait | Original FPS | DXGI FPS | Sample to original | Median stop | Stop p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Poll | 26.66 | 53.11 | 64.63 ms | 86.30 ms | 109.07 ms |
| Event | 26.66 | 53.21 | 64.28 ms | 85.75 ms | 105.94 ms |
| Event with shorter deadline | 27.25 | 54.58 | 69.41 ms | 90.13 ms | 109.51 ms |

In the event-only run, the thread spent a median 13.54 ms per sampled
wait blocked on the event. The CPU can yield this time while the GPU
works. The end-to-end gain was negligible. All five RGBA captures of
one fixed pair matched the polling reference. Latency uses scripted camera
motion and DXGI counter observations. Physical mouse and scanout remain
unmeasured. Sustained 60 FPS remains open.

After building the SDK Cube and the early control above, use fresh names.

```sh
f=experimental/fg402
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/sustain.dll
python3 -B "$f/sustain.py" baseline
python3 -B "$f/sustain.py" event --handoff park
python3 -B "$f/sustain.py" mix --handoff cycle
python3 -B "$f/sustain.py" mixOff --handoff cycle --no-apple-hud
python3 -B "$f/sustain.py" event --handoff park --verify
```

### GPU work in the SDK 2.4.0 Cube

The [GPU trial](../experimental/fg402/gpu_trial.py) is opt-in. It reuses the
unfiltered center values in twelve FG residual passes and shares a tile of
log colors between neighboring output pixels in both upscaler postpasses.
It keeps the 4.1.2 FSR4L-i8 model, FG 4.0.2, swapchain 3.1.7, early recording,
mode 4 and the event wait. The SDK [input list](../experimental/fg402/versions.py)
pins commit `7539ae8`. The [shader comparison](../experimental/fg402/shaders.py)
uses the older FG 4.0.1 binary as a reference to identify matching passes
when preparing the translation. Each timed run checks the active 4.0.2
provider hash, version and shader replacements.

On M4 Pro, four hidden runs in control, trial, trial, control order each
processed 576 originals and 576 generated frames. Every run alternated
48 and 56 steps in six blocks. At 56 steps each variant kept 516 inputs
after excluding eight at the start and two at the end of each block.
The output was 3440 × 1440 at Performance with sharpness 0.7.

| Variant | Original FPS | DXGI FPS | Median camera stop | Stop p95 |
| --- | ---: | ---: | ---: | ---: |
| Control | 28.92 | 57.77 | 79.54 ms | 89.86 ms |
| GPU trial | 28.29 | 56.48 | 80.38 ms | 98.13 ms |

WindowServer GPU time varied between runs. The trial showed no end-to-end
gain and stays off by default. Camera stops are scripted and end at a DXGI
counter observation. The [isolated replay](../experimental/fg402/gpu_replay.py)
checked 58,397,248 bytes after each of the two Metal segments. It excludes
the D3D12 passes, transfers and presentation. All 48 upscaler parity frames
and five RGBA captures of one fixed Cube pair matched the references.

After building the sustained Cube above, use fresh names and private
directories for the trial and optional tensor capture.

```sh
f=experimental/fg402
python3 -B "$f/gpu_trial.py" build
.local/fsr412/probe .local/fsr412/guarded --parity .local/fg402/gpu/matrix
python3 -B "$f/gpu_trial.py" trialCapture --tuned --capture
python3 -B "$f/gpu_trial.py" controlA
python3 -B "$f/gpu_trial.py" trialA --tuned
python3 -B "$f/gpu_trial.py" trialB --tuned
python3 -B "$f/gpu_trial.py" controlB
python3 -B "$f/gpu_replay.py" build
python3 -B "$f/gpu_replay.py" tensorCapture
python3 -B "$f/gpu_trial.py" replay
```

### Overlapping Metal preparation and Cube rendering

The [hidden Cube trial](../experimental/fg402/overlap_trial.py) keeps SDK 2.4.0,
4.1.2 FSR4L-i8, FG 4.0.2, swapchain 3.1.7 and input mode 4. On M4 Pro it
renders at 1720 × 720 and outputs 3440 × 1440 at sharpness 0.7. Both timed
variants use the same DXGI build, early FG recording and an event wait.

* [Metal](../experimental/fg401/tail/metal.mm) records commands for the next
  segment on the CPU while the current segment runs. The shared buffer
  contents and submission still wait for the D3D12 producer. The consumer
  still waits for Metal completion.
* [DXGI](../experimental/fg401/game/input_wait.hpp) can wake the input limiter
  after the first Metal segment. The control uses the final segment.
* Cube submits camera-independent clouds before sampling input. Schedule Q
  queues the HUD in order and calls Present before waiting for HUD completion.
  This part requires renderer support. The combined result is specific to Cube.

Separate queue traces measured a median 9.72 ms from scene completion to FG
start in A and 8.91 ms in Q at 56 steps. This interval includes upscaling
and HUD work. Overlapping queue timestamps can include waits.

Four runs in A, B, B, A order each processed 768 originals and 768 generated
frames. Each 96-input block drops the first eight and last two samples,
leaving 688 per workload per variant. Stops measure a scripted camera event
until DXGI reports the corresponding original. Physical input and display
scanout are outside this measurement. Gap p95 uses the larger of each pair
of presentation intervals.

| Steps | Schedule | Original FPS | DXGI FPS | Stop median | Stop p95 | Gap p95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 48 | A control | 29.88 | 59.77 | 76.21 ms | 89.67 ms | 20.54 ms |
| 48 | B trial | 31.27 | 62.41 | 69.26 ms | 80.63 ms | 23.03 ms |
| 56 | A control | 28.61 | 57.20 | 79.24 ms | 98.72 ms | 21.51 ms |
| 56 | B trial | 29.94 | 59.93 | 66.98 ms | 84.90 ms | 23.00 ms |

A separate 3,072-input trial averaged 60.02 DXGI FPS across both workloads.
At 56 steps it reached 29.30 original FPS and 58.61 DXGI FPS. Only one of
16 heavy blocks reached 60 FPS. The median stop was 72.45 ms. Five packed
images of one deterministic pair matched byte for byte, including both
pre-HUD images and the generated frame. The trial stays opt-in.

To isolate the changes that could transfer to a game, four additional runs
kept renderer A identical except for linker timestamps. Each run processed
384 inputs. At 56 steps, preparing Metal commands ahead of time and waking
on the first event raised throughput from 57.38 to 59.68 DXGI FPS. Median
stop latency rose from 74.88 to 81.33 ms and the p95 gap from 21.00 to
23.02 ms. The camera sample was already 6.39 ms older at the corresponding
original. This limits the benefit of moving the wakeup earlier in DXGI.

After building the sustained Cube above, use fresh run names.

```sh
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/overlap.dll
t=experimental/fg402/overlap_trial.py
python3 -B "$t" build
python3 -B "$t" imageA --capture
python3 -B "$t" imageB --method Q --prepared --sky --event --capture
python3 -B "$t" report --images imageA imageB
python3 -B "$t" a1 --event --blocks 8
python3 -B "$t" b1 --method Q --prepared --sky --event --blocks 8
python3 -B "$t" b2 --method Q --prepared --sky --event --blocks 8
python3 -B "$t" a2 --event --blocks 8
python3 -B "$t" report --compare a1 b1 b2 a2 --blocks 8
python3 -B "$t" warm --method Q --prepared --sky --event --blocks 32

# Same renderer for all four runs
python3 -B "$t" fixed1 --event
python3 -B "$t" fixed2 --event --first-stage --prepared
python3 -B "$t" fixed3 --event --first-stage --prepared
python3 -B "$t" fixed4 --event
python3 -B "$t" report --compare fixed1 fixed2 fixed3 fixed4 --first-stage
```

### Adaptive DXGI wakeup in Cube

The opt-in `METAL_FG_HANDOFF=adaptive` setting uses the existing asynchronous
DXGI worker and input mode 4. The [worker](../experimental/fg401/game/overlap.hpp)
publishes the measured duration of the first Metal segment with its job ID.
The [input limiter](../experimental/fg401/game/input_pacing.hpp) combines this
duration with the time when DXGI first observes at most two pending outputs.
It can wake before the second segment ends. When presentation falls behind,
it can hold the input sample for up to another 0.8 ms after observing the
final signal, within the original time budget. GPU ownership fences stay
in place. Games retain their existing defaults.

The M4 Pro test used SDK 2.4.0, FG 4.0.2, upscaling 4.1.2 FSR4L-i8 and
swapchain 3.1.7. Both policies used the same prepared Metal commands and
unmodified schedule A at 3440 × 1440, Performance, sharpness 0.7. The
Cube-only `paired` mode alternated policies every 48 inputs inside one
process. Each workload saw both orders. Of 1,536 originals and 1,536
generated frames, each workload retained 304 pairs per policy after
excluding the first eight and last two inputs of every half-block.

| Steps | Wake policy | Original FPS | DXGI FPS | Stop median | Stop p95 | Gap p95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 48 | Final event | 28.56 | 56.88 | 79.52 ms | 118.74 ms | 22.63 ms |
| 48 | Adaptive | 29.29 | 58.61 | 77.95 ms | 97.73 ms | 22.03 ms |
| 56 | Final event | 28.79 | 57.46 | 78.31 ms | 93.47 ms | 20.50 ms |
| 56 | Adaptive | 28.62 | 57.25 | 80.76 ms | 95.72 ms | 23.04 ms |

At 56 steps neither policy reached 60 FPS in any of eight measured
windows. Five of 24 logged adaptive samples woke early. The other 19
used the recovery interval. Each policy captured 29 scripted stops at
this load. Stop latency ends at the DXGI observation of the original
frame and excludes physical mouse and scanout latency. Both pre-HUD
inputs, both originals and the generated image matched byte for byte
in a separate fixed-pair capture. Keep adaptive wakeup experimental.

After building the overlap trial above, use fresh names.

```sh
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/adaptive.dll
t=experimental/fg402/overlap_trial.py
python3 -B "$t" wakeTest --prepared --wake paired --blocks 16
python3 -B "$t" wakeTest --prepared --wake paired --blocks 16 --verify
python3 -B "$t" wakeA --prepared --wake park --capture
python3 -B "$t" wakeB --prepared --wake adaptive --capture
python3 -B "$t" report --images wakeA wakeB --wake adaptive
```

### KCD2 world camera and input pacing

The earlier KCD2 control paired the 4.1.2 Lite model with the
4.0.1 provider from SDK 2.3.0. It requests a world-space
camera, UI correction, asynchronous FG and pacing mode 3. The [current launcher](#sdk-240-in-kcd2) uses mode 4. The stationary view remains
available for isolated Cube controls.

The [camera observer](../experimental/fg401/game/camera_probe.hpp) checks the
current motion-vector render target and viewport. The KCD2 shader cache
maps the per-view block to a direct root CBV at `b0, space1`. Its row-packed
world position starts at byte 544 and its unjittered projection at byte 1072.
The observer copies the current view before the HUD pass, validates the
projection and screen-to-world rays, and supplies normalized world axes to
[AMD PrepareV2](https://gpuopen.com/manuals/fsr_sdk/techniques/frame-interpolation-api/).
When the observer cannot resolve a unique valid view, only the upscaled
original is presented. A missing view does not reactivate the fixed test camera.

Build the following in a fresh test directory. The hidden camera fixture
alternates separate motion and combined color/motion targets. It checks
24 inputs, 48 presentations and five sampled camera payloads. Its negative
control corrupts one basis and requires 24 originals and 23 generated frames.

```sh
m=experimental/fsr412
g=experimental/fg401/game
a=.local/fg401/async-check
mkdir -p "$a/world-camera"
python3 -B "$m/build_cube.py" --kcd --out "$a/response-transfer"
WF_FG401_ASYNC_BUILD=1 sh "$g/build.sh" "$a/world-camera/dxgi.dll"
python3 -B "$g/perf/camera_fixture.py" view1 --dll "$a/world-camera/dxgi.dll" --pair "$a/response-transfer"
python3 -B "$g/perf/camera_fixture.py" reject1 --dll "$a/world-camera/dxgi.dll" --pair "$a/response-transfer" --reject
python3 -B "$m/kcd.py" dry
```

For the scripted input comparison, use a fresh name and add `--stress 0`,
`--stress 3` or `--stress 4` to the positive fixture command. Mode 0 removes
the extra wait. Mode 3 uses a shorter budget. Mode 4 waits for the Metal
handoff or the budget limit. These measurements end at the DXGI counter.

In a separate SDK 2.4.0 test with FG 4.0.2 and pacing mode 4, KCD2 supplied
zero X and Y diagonals in both projection fields. When both pairs are
zero, the observer verifies vertical FOV and aspect using the independent
screen-to-world basis. It still checks the clip planes, viewport, origin,
axes and ray directions. Repeated draws sharing a target and viewport
use one entry, conflicts remain invalid, and recently bound camera
buffers have priority in the bounded upload cache.

The [crowded Cube fixture](../experimental/fg402/camera_city.py) adds 300
bindings per input. With `--rays` it also zeroes the projection and touches
520 unrelated upload buffers after binding the camera. It verified 24
originals, 24 generated frames and five sampled camera payloads. In KCD2
the ray check admitted live views, but some lookups still missed. A miss
after a generated frame disables FG. Switching FG off and on waits for
pending presentations and resets history on reactivation. The duration
of each wait was not measured.

With the SDK 2.4.0 Cube artifacts and prepared Metal library available,
run the isolated camera check with a fresh name.

```sh
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/city-rays.dll
python3 -B experimental/fg402/camera_city.py citycam1 --rays --dry-run
python3 -B experimental/fg402/camera_city.py citycam1 --rays
```

The [cached address test](../experimental/fg402/upload_gap.py) touches 520
unrelated buffers **before** binding a camera at offset 512. The previous
observer lost every third input when the scene reused a saved GPU address
(24 originals, 16 generated). DXGI now indexes the live upload buffer
again on a successful `Map`. It reads and validates the current view at
handoff. It retains neither the caller's CPU pointer nor a substitute view.
The same test produced 24 originals and 24 generated frames. A separate
invalid orientation test still skipped only that input. A persistently
mapped buffer evicted without another map or address query may still miss.

The longer test alternates the cloud workload every 96 inputs. It leaves
the saved address idle for 64 inputs per block so it can be evicted again.
With default AMD pacing, 16 blocks produced 1,536 originals and 1,536
generated frames. All input rows matched the generation and capture
counters. After eight warmup inputs the DXGI counter averaged 58.99 FPS,
with p99 of 22.01 ms and one interval over 33.33 ms (38.00 ms). The
counter measures presentation progress. Display scanout and physical
mouse latency are outside the scope of this test.

With `--pacing even`, the 16-block run kept the same counts but had a
166.08 ms interval. It missed a scripted input phase and is unsuitable
for a latency comparison. A 32-block run with that setting produced
3,072 originals and 3,072 generated frames. Its longest interval was
32.51 ms during startup and 31.07 ms afterward, at 54.10 FPS after
warmup. The launcher retains default pacing.

```sh
WF_FG401_ASYNC_BUILD=1 WF_FG402_CUBE=1 sh experimental/fg401/game/build.sh .local/fg402/upload.dll
python3 -B experimental/fg402/upload_gap.py cammap1 --dry-run
python3 -B experimental/fg402/upload_gap.py cammap1
python3 -B experimental/fg402/upload_gap.py camstress1 --blocks 16
python3 -B experimental/fg402/upload_gap.py camstress2 --blocks 32 --pacing even
```

The optional `--control` run needs the historical `city-rays.dll` from
before the Map hook. Rebuilding that DLL from current sources includes
the fix.

For the earlier FG 4.0.1 control, set `WF_KCD_BOTTLE` to the prefix containing
Windows Steam and KCD2. Start with that Steam client closed and use a new name.

```sh
export WF_KCD_BOTTLE=/absolute/path/to/steam-prefix
run=k412world
python3 -B "$m/kcd.py" check "$run"
python3 -B "$m/kcd.py" steam "$run"
# Wait for Steam to sign in before requesting the game.
python3 -B "$m/kcd.py" game "$run"
```

Check for changing `CAMERA_PAYLOAD` values during a turn, `admitted=1`,
`linked=1` during continuous motion and corresponding `PREPARE` and `DONE`
events. Investigate `CAMERA_MISS` before comparing FPS. Check `UI_REFERENCE recorded=` in the game's DXGI
log. The [replay script](../experimental/fsr412/edge_replay.py) accepts a capture
folder with the two original colors, both pre-UI surfaces, the intermediate
frame and `triplet.json`. It checks input hashes on both sides of the HUD
draw. Cube supplies its own depth and motion vectors. The wall crop at
(1840, 160), size 400 × 250, went from 99 new dark centers to zero under
the [edge test](../experimental/fg401/game/inspect_edges.py). Low-contrast
overlays can still be mistaken for scene pixels.

Load a save, select AMD FSR Performance at 3440 × 1440, set sharpness to
0.7 and close the menu. After at least a minute of steady gameplay, look for
`KCD_LITE` GPU completions in `steam.log` and `ASYNC_DONE` in `dxgi.log`.
`WARM_READY` only indicates that shaders are ready.
The measurement script checks the provider ID for 4.0.1 and 4.0.2.
Use `--originals-only` in place of `--require-async` to inspect an interval
with a selected provider and zero generated frames. Use `--mixed` with
`--require-async` to count stops and starts in a partially generated
interval. The default check still requires one generated frame per original.

```sh
python3 -B experimental/fg401/game/measure.py ".local/hud-probe/kcd2-fg401/runs/$run" --seconds 60 --require-async
```

### Checks without a game

These checks cover the provider version, synthetic shader inputs, queue
binding and measurement validation. They run without the private model assets. The
full test suites also require translated shaders and saved local captures.

```sh
(cd experimental/fsr412 && python3 -B -m unittest test_provider_version test_lite.ParserTests)
python3 -B -m unittest discover -s experimental/fg401/game/fixture
(cd experimental/fg401/game/perf && python3 -B -m unittest test_lead test_latency)
python3 -B -m unittest discover -s experimental/fg401/game -p test_measure.py
```

#### Cube mouse response

The [input test](../experimental/fg401/game/perf/lead.py) runs without Steam.
Use a fresh name for each run. These commands keep Performance at 1720 × 720
with 3440 × 1440 output, 48 cloud steps and the default AMD pacing.

```sh
p=experimental/fg401/game/perf/lead.py
python3 -B "$p" reference1 A1HLMMLH1A 52 --fixed --fg316
python3 -B "$p" current1 A1HLMMLH1A 52 --fixed
python3 -B "$p" current2 A1HLMMLH1A 52 --fixed
python3 -B "$p" reference2 A1HLMMLH1A 52 --fixed --fg316
python3 -B "$p" mouseTest A1HLMMLH1A 84 --mouse
```

In the visible test, move the pointer horizontally inside the image and
pause briefly between movements until the window closes. The test records
the latest horizontal position and message time sampled by each frame.
In `lead.json`, `move` measures milliseconds from that message to the DXGI
counter increment for the corresponding original frame. This excludes the
sensor, input delivery before Cube and panel scanout. `lead` counts pending
outputs at camera sampling. `post` counts them just after Present.

`A` keeps the original order. `G` and `D` wait for at most one or two pending
outputs before starting the scene. `1` and `2` apply the same limits after
rendering the camera-independent sky, then wait for the scene and HUD
together. `R` and `S` additionally call Present before the final HUD wait.
`H` uses that order with one pending output and keeps the sky in the scene.
`L` and `M` use the same path but allow two pending outputs after 32% or
39% of the previous frame period has elapsed. The GPU fence still guards
reuse of the command allocators. These options affect Cube only.

`--fg316` selects the original AMD 3.1.6 generator for a hidden control
run. The upscaler stays at 4.1.2 Lite. The test checks the active provider,
pre-HUD capture, generation and presentation counts in each run. For each
mode, pool the central samples of each block, skipping the first eight and
last two inputs. The earlier and later blocks help expose changes in load.

## Standard build (4.0.2)

`./build.sh` opens the shell menu. Its commands are `build`, `verify` and
`status`. Building requires macOS, a verified local native dylib input, an
LLVM-MinGW compiler (`MINGW_CXX`) and Wine's `winebuild` (`WINEBUILD`). It
assembles an ignored `release/` directory and leaves Wine, bottles and games
untouched.

Initialize the pinned SDK submodule before building.

```sh
git submodule update --init src/vendor/FidelityFX-SDK
```

The `v2.4.0` commit is fixed by this repository. GitHub displays the SDK as a
linked repository. The API-header and provider hashes are recorded in
`src/vendor/fsr-sdk-2.4.0-lock.json`. The compatibility link
`src/vendor/fsr-sdk` points into its `Kits/FidelityFX` directory.

```sh
./build.sh build
./build.sh verify
```

The package contains `lib/metal-fsr4.dylib`, Wine PE implementations of the
FidelityFX loader/upscaler names, an FG forwarding PE, and an optional DXGI
proxy. `verify` checks package layout and binary formats, not rendering. A
successfully built PE or a loaded DLL alone does not prove that a game executed
the Metal network or displayed generated frames.

### Testing the Metal shaders

The pinned dylib keeps its original shaders when you rebuild the PE files.
To test the temporal and convolution changes, start with a complete external
4.0.2 asset directory containing `shaders/`, `weights/` and `presets/`.
Use an isolated copy for the candidate and keep the original as the control.

```sh
assets=/absolute/path/to/4.0.2
candidate="$(mktemp -d)" &&
  cp -RL "$assets/shaders" "$assets/weights" "$assets/presets" "$candidate/" &&
  cp src/shaders/fsr4_metal_temporal.metal \
    src/shaders/wine_temporal_batch_convolutions.metal "$candidate/shaders/"
```

In a fresh process, prefix the launch command below with
`METAL_FSR4_ASSET_ROOT="$candidate"`. Use `METAL_FSR4_ASSET_ROOT="$assets"`
for the control. Both paths must be absolute. Keep the same model preset,
neural height, scene and frame generation settings for each comparison.

Both Metal tests run independently of the model weights. The first checks
rounding boundaries and special values. The second compares the four tiled
convolutions with integer dot products and quantization on the CPU, including
partial tiles and extreme signed inputs.

```sh
test_dir="$(mktemp -d)" &&
  clang++ -O2 -std=c++17 -fobjc-arc -framework Metal -framework Foundation \
    experimental/temporal/check-half.mm -o "$test_dir/check-half" &&
  "$test_dir/check-half" src/shaders/fsr4_metal_temporal.metal &&
  clang++ -O2 -std=c++17 -fobjc-arc -framework Metal -framework Foundation \
    experimental/temporal/check-convolutions.mm -o "$test_dir/check-convolutions" &&
  "$test_dir/check-convolutions" src/shaders/wine_temporal_batch_convolutions.metal
```

## AMD ML Frame Generation 4.0.1 probe

The [isolated cube](../experimental/fg401/probe.py) requests AMD provider
`f600000081000001` through the versioned SDK API. It runs the original AMD
frame generation dispatch with 78 translated matrix shaders on D3DMetal.
The [test adapter](../experimental/fg401/adapter.cpp) forwards only the FG
extension. The test rejects missing camera data, a provider mismatch or an
alternate generation backend. The probe uses a fixed camera, depth and motion vectors.
Game integration and HUD composition are outside this test.

The current submodule provides FG 4.0.2. The shader comparison and older
control also need [AMD's 4.0.1 provider](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/blob/60f4ea81909200d8542eca14dccb2628b763a9a3/Kits/FidelityFX/signedbin/amd_fidelityfx_framegeneration_dx12.dll)
at `.local/fg401/sdk/amd_fidelityfx_framegeneration_dx12.dll`. The probe checks
the provider against its original SHA-256 manifest.

Use the local `.local/fg401/inputs.json` configuration with absolute paths.
`runtime` points to the Wine tree, `d3dmetal` to the GPTK runtime directory,
`scene` to the fixture with the original FFX loader, upscaler, DXC and DXIL DLLs,
`driver` to the matching local AMD `amdxcffx64.dll`, `loader` to the project's
PE upscale loader, `native` to the arm64 upscaler library and `assets` to
the 4.0.2 asset root. Set `shaders` to the `fg401-shaders` directory produced
by the translator. External binaries and translated shader data stay local.
The build requires LLVM-MinGW and the pixel checker requires NumPy.

```sh
sh experimental/fg401/build.sh
python3 experimental/fg401/translate.py
# After pointing shaders at the verified translation, check inputs and run.
python3 experimental/fg401/probe.py
python3 experimental/fg401/probe.py --run --wide
python3 experimental/fg401/probe.py --run --wide --timing 40 --fsr-only
python3 experimental/fg401/probe.py --run --wide --timing 40
python3 experimental/fg401/probe.py --run --wide --timing 40 --gpu-timing
```

Omit `--wide` for 1280 × 720. The pixel test compares the intermediate
image with both neighbours and checks the current frame against a separate
scene readback. Timing mode skips those copies and counts output callbacks
through the final drain. These rates measure the test pipeline, not scanout.
The control (`--fsr-only`) uses the same scene and upscaler with direct DXGI
Present calls. It skips FG initialization and requires one successful Present
per input. The ordinary timing run measures the complete FG path. Compare
wall times per input after discarding the first five frames in each run.
Use `--gpu-timing` separately to bracket the AMD generation dispatch with
D3D12 timestamps on the synchronous queue. This excludes Prepare, presentation
and upscaling. The probe reads the timestamps after the final drain and
rejects missing, reversed or overlapping intervals. Compare the instrumented
run against ordinary FG to check for measurement overhead.
The optional `translate.py --paired` experiment uses two K steps per iteration.
Pass its build directory to `probe.py --paired DIR` to reproduce the comparison.
It was slower on the test M4 Pro, so the default uses one step.

<details>
<summary>Shader profiling, native Metal replay and frame pacing diagnostics</summary>

For localization only, use `probe.py --run --wide --timing 101 --gpu-prefixes`.
On the tested D3DMetal build, timestamp differences inside a single list
were proportional to dispatch count even for very different grids. The
hidden probe instead measures command lists truncated at 12 different
points. It verifies all 5 Prepare and 191 generation steps and their
pipeline identities, then estimates section costs by subtracting median
prefix times. Four sweeps alternate direction, with a complete frame after
each sample. The next frame's wall time provides a separate cross-check.
This diagnostic omits suffix work and produces invalid intermediate pictures.
Never use its callbacks for image checks or performance claims about FPS.

Two other opt-in translations use the pinned reference cache for unchanged
shaders. `translate.py --tree` changes the register selector in the last
18 matrix shaders. `translate.py --vector` groups adjacent transposed FP16
and FP8 reads in 26 matrix shaders. Use the same switch plus the resulting
directory with `probe.py`. First compare `prev.rgba`, `generated.rgba` and
`current.rgba` byte for byte with the reference pixel run. Then alternate
ordinary full-graph runs using `--wide --timing 40 --gpu-timing`. Neither
switch changes the default shader manifest.

Run `python3 experimental/fg401/compare.py CAPTURE_A CAPTURE_B A1 B1 B2 A2`
with the six run directories. The timing directories can also be ordered
B/A/A/B. The comparison rejects missing frames, reused directories, different
camera sequences, unequal sampled pixels and partial profiles. Each reported
median comparison averages the two run medians for that variant.

#### Replaying AMD FG shader 176

The [capture](../experimental/fg401/capture176.hpp) copies the raw buffers before
and after step 181 on frame 4. Use the reference shader cache and the wide
eight-frame pixel test. This opt-in path keeps the complete FG graph and
requires about 480 MB extra disk space for the raw buffers per capture.
Set `WORK` to the `work` subdirectory of the reference translation and
`CAPTURE` to the directory printed by the capture command. Use a Python
interpreter with NumPy.

```sh
python3 experimental/fg401/probe.py --wide --run --capture176
src=experimental/fg401/native176
out=.local/fg401/native176
python3 "$src/generate.py" "$WORK" --layout loops
xcrun clang++ -fobjc-arc -std=c++17 -O3 -Wall -Wextra -Werror \
  -framework Foundation -framework Metal "$src/replay.mm" -o "$out/replay"
python3 "$src/benchmark.py" "$CAPTURE" --kernels "$out/loops" --run
"${MINGW_CXX:-$HOME/llvm-mingw/bin/x86_64-w64-mingw32-clang++}" \
  -std=c++17 -O2 -Wall -Wextra -Werror -static -municode "$src/dx12.cpp" \
  -o "$out/dx12.exe" -ld3d12 -ldxgi -ldxguid
python3 "$src/dx12.py" "$CAPTURE" --run
```

The [native generator](../experimental/fg401/native176/generate.py) pins the
input shader, disassembly and generated Metal sources. Each pair uses
`reference.metal` for A and `resident.metal` for B. The layout determines
which optimizations are present.

| Layout | A | B |
|---|---|---|
| `loops` | Historical Metal | Direct loops |
| `original` | Historical Metal | Retained matrix accumulators |
| `combined` | Historical Metal | Both changes |
| `direct` | Direct loops | Both changes |

The default layout writes directly to `$out`. Other layouts use a subdirectory
of the same name. The Metal replay alternates A/B/B/A/B/A/A/B, discards eight
warm-ups and measures 24 dispatches per version. The DX12 replay uses the
captured fixture's translated DXIL with its own Wine prefix. It measures
24 dispatches after eight warm-ups and checks the GPU interval against host
time to fence completion. Both paths restore the same input and compare all
232,915,648 output bytes with the captured result after every dispatch.
Restore and readback are outside the measured interval. The APIs use different
timers and resource bindings. These isolated times cannot predict full-frame
performance. Neither replay installs a shader into the game or the FG graph.

#### Measuring passes 168 through 176 together

The [range experiment](../experimental/fg401/native_range/measure.py) replays
steps 173 through 181 of frame 4. It runs five matrix kernels interleaved
with four border clears, preserving dependencies through one scratch buffer.
It checks the full 232,915,648 bytes against AMD after pass 175 in an untimed
prefix test and after pass 176 on every complete run. The two capture options
are mutually exclusive. Use the reference shader cache and the same NumPy
environment as the cube. Set `REFERENCE` to the directory containing both
`work` and `fg401-shaders`. Set `CAPTURE` to the new range capture directory.

```sh
sh experimental/fg401/build.sh
python3 experimental/fg401/probe.py --wide --run --capture168-176
src=experimental/fg401/native_range
sh "$src/build.sh"
python3 "$src/prepare.py" "$REFERENCE"
python3 "$src/test_even.py" "$REFERENCE/work"
python3 "$src/measure.py" "$CAPTURE"
python3 "$src/measure.py" "$CAPTURE" --run metal
python3 "$src/measure.py" "$CAPTURE" --run dx12
python3 "$src/measure.py" "$CAPTURE" --run hybrid
```

The Metal test compares the original control flow and direct loops using
one GPU interval per group. The DX12 test measures the nine dispatches in
one command list and times full scratch copies separately. The hybrid test
alternates the current DX12 path and a synchronous Metal round trip in the
same Wine process. Both start with input in a D3D12 UAV and end with the
result available in that UAV. The measured wall time includes encoding,
transfers, the Wine call and waits. Pipeline creation, input reset and the
final reference readback are outside both intervals. A/B/B/A/B/A/A/B runs
once for warm-up and six more times for 24 measurements per path.

The hybrid test pins one specific wide input and constants. It transfers
the first 16 MiB each way and checks the remaining bytes at both checkpoints.
It makes no assumption that this window works for other inputs or resolutions.
The [bridge](../experimental/fg401/native_range/bridge.mm) runs only in the
replay. The full generation test below also measures the cost of splitting
the surrounding command list. No game settings or runtime defaults change.

#### Full generation with native Metal passes

The [wide cube experiment](../experimental/fg401/tail/run.py) runs the full
AMD 4.0.1 graph at 3440 × 1440 with Balanced input and neural height 720.
The five Prepare passes are common to all variants. The hidden cube checks
the order, grid sizes and bindings of the 191 generation passes and stages
its provider copies inside a disposable Wine prefix. This test has no effect
on games or the default launcher.

| Mode | Native passes | Scratch transfer |
| --- | --- | --- |
| `control` | None | All dispatches on D3DMetal |
| `metal` | 156–188 | 64 MiB each way, CPU copies |
| `wide` | 154–188 | 64 MiB each way, CPU copies |
| `direct` | 154–188 | 64 MiB each way, persistent mappings |
| `dual` | 91–106 and 154–188 | 16 and 64 MiB each way, persistent mappings |
| `fused` | Same as `dual`, resident matrix accumulators in 154 | Same as `dual` |
| `front` | 57–106 and 154–188 | 24 and 64 MiB each way, persistent mappings |
| `matrix` | Same as `front`, specialized matrix loads and channel stores | Same as `front` |
| `middle` | 57–148 and 154–188, including 8 weight-only passes | 28 and 64 MiB each way, persistent mappings |
| `tiles` | Same as `middle`, optimized matrix passes 154–188 | Same as `middle` |
| `stem` | 2–148 and 154–188, including 16 weight-only passes | Same as `middle` |
| `shared` | Same as `stem` | Both APIs use one mapped scratch buffer |
| `fast` | Same as `shared`, five specialized matrix passes | Same as `shared` |

The [matrix generator](../experimental/fg401/tail/matrix.py) specializes 57 programs in `middle` and 42 in `matrix`.
It matches the original addresses of the eight elements per lane, loads
compatible FP16 tiles directly, caches converted E4M3 weights once, and
reuses A and B across four FP32 accumulator tiles. Computed inputs and
dynamic FP8 activations retain their staged loads. It writes individual
channels directly and rounds subnormal FP8 values to the nearest even
multiple of 2⁻⁹. Passes 63, 65, …, 77 each use two SIMD groups, a shared
reduction and Metal safe math to preserve FP16 results.

The [tile generator](../experimental/fg401/tail/tiles.py) checks the source
hash for each of the 18 even-numbered passes in the second Metal stage.
[FP16 passes](../experimental/fg401/tail/accumulate.py) retain their FP32
accumulators and pass 154 writes the masked ReLU output directly.
[Passes 166, 176 and 186](../experimental/fg401/tail/activation.py) reuse
input fragments and decode aligned E4M3 blocks. The twelve remaining
[residual blocks](../experimental/fg401/tail/residual.py) use named SIMD
fragments for convolution, expansion and projection. They preserve the
original order of the multiply-accumulates, E4M3 rounding points and
unfiltered center samples. The mapping of fragment elements to lanes was
verified on an M4 Pro with SIMD width 32 at the fixed dimensions above.
Revalidate it against `control` on any other target.

In `stem`, the [first 55 passes](../experimental/fg401/stem) extend the early
stage to pass 2. Pass 18 uses an 8 × 8 group. The eight matrix passes
26, 29, …, 47 use four SIMD groups with safe math for the reduction.
[Combined specializations](../experimental/fg401/tail/compact.py) keep FP32
accumulators across matrix operations and unroll the final stores in 27
early passes. Twelve late residual passes decode E4M3 through a 256-entry
table and round FP32 directly to an E4M3 value representable in half.
This leaves passes 0–1, 149–153 and 189–190 on D3DMetal.

For cost estimates of the original D3DMetal passes 2–90, run
`python3 experimental/fg401/probe.py --wide --timing 101 --gpu-prefixes --front-cost --run`.
The probe subtracts medians of truncated submissions. These diagnostic
frames cannot be used to measure throughput or validate images.

The [two-stage bridge](../experimental/fg401/tail/live.hpp) executes passes
149–153 on a separate D3D12 list for `middle`, `tiles`, `stem`, `shared` and
`fast`. Earlier two-stage variants keep 107–153 on that list. When using
separate persistent mappings, Metal wraps each buffer once, blits input
to the working buffer and writes results directly into the upload mapping.
Each segment also has two D3D12 copies.

For `shared` and `fast`, the [device observer](../experimental/fg401/capture176.hpp)
requests a custom write-back heap only for the pinned 232,915,648-byte
raw UAV. Its backing is padded to 232,980,480 bytes for page alignment.
The [Metal implementation](../experimental/fg401/tail/metal.mm) wraps that
mapping once. Both APIs operate in place. The command queue fences and
Metal completion waits still separate their writes. The probe checks the
UAV identity and mapping on each handoff. A failed allocation, mismatched
view or unaligned pointer fails the experiment. This was tested on a single
M4 Pro with D3DMetal at the fixed dimensions above.

A zero byte count in those two modes refers to explicit scratch transfers.
Loading weights, updating constants and taking diagnostic snapshots still
involve copies. The [FP16 generator](../experimental/fg401/tail/fast_fp16.py)
reuses matrix loads in 156 and 188. The [activation generator](../experimental/fg401/tail/fast_activation.py)
feeds fragments directly to 166, 176 and 186 and unrolls the ReLU and
residual addition loops in 176. Pass 154 keeps its previous implementation.

Use the reference translation above and arm64 Python with NumPy. Keep the
printed directories in order. Each pixel run saves four large working
buffers, so allow about 1.5 GB per capture until verification.

```sh
src=experimental/fg401/tail
python3 "$src/prepare.py" "$REFERENCE"
sh "$src/build.sh"
sh experimental/fg401/build.sh
python3 "$src/test_tiles.py"
python3 "$src/test_compact.py"
python3 "$src/test_stages.py"
python3 "$src/test_shared.py"
python3 "$src/test_fast_activation.py"
python3 "$src/test_fast_fp16.py"
python3 "$src/test_pace.py"
for mode in control stem shared fast
do
    python3 "$src/run.py" "$mode" --run || break
done
for mode in stem shared fast fast shared stem
do
    python3 "$src/run.py" "$mode" --timing 80 --run || break
done
python3 "$src/benchmark.py" --captures "$CONTROL" "$STEM" "$SHARED" "$FAST" \
    --timings "$A1" "$B1" "$C1" "$C2" "$B2" "$A2" --output fast-stats.json
python3 "$src/replay_stages.py" "$CONTROL" "$FAST" "$CAP176/b1.bin" \
    --run --output fast-replay.json
```

For the five-way comparison, capture each mode and time `metal wide direct
dual fused` followed by the reverse order. The [comparison](../experimental/fg401/tail/benchmark.py)
requires matching input motion, programs, weights, constants, all eight
generated images and both neighbouring images. It reports differences in
old scratch contents. Below byte 5,032,080, the v5 check permits differences
only at offsets that differed before the first stage and stayed unchanged
in each run. All other early results and the entire late output must match.
The [controlled replay](../experimental/fg401/tail/replay_stages.py) uses frame
4 from both runs and verifies all 232,915,648 bytes at each boundary.

Version 5 captures scratch before 2 and after 148, then before 154 and
after 188. Use `stem`, `shared` or `fast` for full replay. The in-place variants
also check the padding after the raw UAV for stray writes. All 166 constant
bindings must match the supplied sizes. The 16 weight-only passes use
the same view. Version 4 captures start at 57 and use `middle` or `tiles`.
Each replay requires the exact library and shader hashes of its capture. The older
`run.py --compare` and `replay.py` commands are for v1 captures.

Timing runs skip pixel readbacks. Wall time starts at generation submission
after prior work drains and ends at the completion fence. It includes
copies, native calls and waits. The GPU timestamps span gaps between
command lists. Whole-cycle times also include rendering, upscaling, Prepare,
CPU encoding and presentation. The comparison averages the two run medians
after dropping five inputs per run. It reports p95 separately and counts
real and generated callbacks over the full run including the final drain.
Version 5 also counts samples at or below 15 ms. The three intervals in
`split_medians_ms` cover the work before, between and after the Metal calls.
Each includes D3D12 dispatches, any transfers and synchronization.
Comparisons with an in-place variant also count whole generation times
at or below 5, 8 and 12 ms.

#### Measuring presentation cadence

In v4 and v5 timing runs the [observer](../experimental/fg401/tail/pace.hpp) follows
the replacement swapchain created by the AMD wrapper. It records QPC
timestamps for the AMD composition callback and for entry into and return
from each backend DXGI Present call. It restores the factory method after
wrapping and the presentation methods after the final drain. The
[analysis](../experimental/fg401/tail/pace.py) requires a single replacement
chain, two successful submissions per input, consistent settings and
alternating generated and real callbacks. The log pairs the two streams by
order. Intervals describe CPU submissions with sync interval zero. Physical
scanout and input latency are outside the scope of the hidden cube.

The cadence report keeps the first ten inputs separate because AMD sent
tightly spaced pairs during startup in the initial 20-input trace. It also
reports the full distribution including startup. The independent generation
time analysis continues to skip five inputs per run. In-place comparisons
also count steady intervals no longer than 1/60 s. The midpoint statistic
measures absolute deviation of each generated submission from halfway
between the adjacent real submissions. Both neighbours must lie within the
steady interval. An optional longer timing run uses `run.py fast --timing 160 --run`.

</details>

## Standard Wine setup

Run the existing game command with Metal FSR enabled for that process, or start
a fresh launcher session with Metal FSR enabled for games installed in the
bottle's `drive_c`.

```sh
WINEPREFIX="$bottle" python3 tools/fsr4-env.py --game "$game_dir" -- "$WINE" "$GAME"
python3 tools/fsr4-env.py --bottle "$bottle" -- "$WINE" "$STEAM_EXE"
```

Use the Wine executable, graphics environment and game arguments for your
current setup. Use `--library` to supply a compatible Metal dylib if it differs
from the one in `release/`. Add `--check` before `--` to prepare and validate the
environment without launching anything. The command finds each installed AMD
FidelityFX DX12 loader and stages its original AMD DLLs under `.local/fsr4-env/`.
For Steam, start a fresh Steam process so its child processes inherit these
settings. Apply `--game` to a command scoped to one game.

The standard provider advertises Metal FSR 4.0.2 alongside the game's existing
FidelityFX providers. A game with a dynamic provider picker can display the new
entry there. Games with fixed graphics menus keep their existing controls.
Explicit FSR 3.1 selection stays on FSR 3.1 by default. To upgrade a game that
explicitly requests a compatible FSR 3.1 upscaler, set
`METAL_FSR4_UPGRADE31=1` before the command. Frame generation is managed by the
game's original provider.

### Manual environment

For a game that loads the FidelityFX DLL by its normal basename, point Wine
at the built package and set the upscaler switches for the **game process**.

```sh
package=/absolute/path/to/fsr-workbench/release
env WINEDLLPATH="$package/lib/wine${WINEDLLPATH:+:$WINEDLLPATH}" \
  WINEDLLOVERRIDES="amd_fidelityfx_loader_dx12=b,n;amd_fidelityfx_upscaler_dx12=b,n${WINEDLLOVERRIDES:+;$WINEDLLOVERRIDES}" \
  Enabled_Metal_FSR4=1 METAL_FSR4_UPGRADE31=1 \
  METAL_FSR4_LIBRARY='\??\Z:\absolute\path\to\fsr-workbench\release\lib\metal-fsr4.dylib' \
  METAL_FSR4_ORIGINAL_LOADER='C:\absolute\path\to\the\game\original\amd_fidelityfx_loader_dx12.dll' \
  "$WINE" "$GAME"
```

`Enabled_Metal_FSR4=1` opts into the Metal 4.0.2 upscaler.
`METAL_FSR4_UPGRADE31=1` additionally allows a game that requests FSR 3.1 to
select it. Omit this switch when the game already requests 4.0.2. Both default
to off. Set `WINE` and `GAME` to the chosen Wine executable and game path, and
replace the example package and Windows paths with real ones.
`METAL_FSR4_LIBRARY` identifies the native dylib, while
`METAL_FSR4_ORIGINAL_LOADER` identifies the game's untouched AMD DLL for
delegation. The latter must point to the original DLL, not back to this
wrapper. The release provider contains its own native PE entry, so it does not
need `METAL_FSR4_HELPER`.

`WINEDLLPATH` and `WINEDLLOVERRIDES` make Wine prefer this package's builtin
FidelityFX PE for those two DLL names. This selection passed an isolated Wine
loader probe, but a game that loads its DLL by an explicit path or before this
override takes effect still needs its own integration. This repository has no
qualified one-line game installer. `METAL_FSR4_ASSET_ROOT` is unnecessary for
the packaged dylib because it extracts its embedded shaders and weights on
first use. Keep the paths and overrides scoped to the game process and leave
the runtime's global DXGI in place.

The standard bridge can forward the game's own AMD FG calls. In KCD2 this
created an AMD FG **3.1.6** context. `Enabled_Metal_FG=1` opts into that bridge
when its DXGI proxy is loaded in the same game process. It cannot add an FG
menu to an unsupported game. AMD FG **4.0.1** uses the separate
[experimental game build](#testing-412-lite-in-kcd2).

For the experimental DXGI adapter and matching Metal FSR provider, these
process settings opt into AMD FG 3.1.6 with a copy of the scene before UI
rendering. Both DLLs must see the same settings at startup.

```sh
env Enabled_Metal_FG=1 METAL_FSR4_FG=amd METAL_FG_CAPTURE_HUDLESS=1 \
  METAL_FG_HUD_QUEUE_BOUNDARY=1 METAL_FG_REQUIRE_EARLY_HUDLESS=1 "$WINE" "$GAME"
```

The queue path requires a recognized backbuffer draw in a separate submission
after the FSR continuation. If the adapter cannot capture a clean image,
it presents the real frame alone. In a diagnostic build, use
`python3 experimental/cube/check-hud-commands.py hud-commands.log --expect-generation amd`
to check that specific queue capture and the generation counters. An earlier
capture on a partial UI draw can also feed the generator. It does not prove
the second command list was the boundary.

For the cube with the diagnostic DXGI adapter, select `WF_CUBE_PROVIDER=fsr4`,
`WF_CUBE_EXTERNAL_FG=1`, `WF_CUBE_PROFILE_PROBE=all` and
`WF_CUBE_HUD_BOUNDARY_PROBE=separate-list`. This cycles through Balanced,
Performance, Ultra Performance, Native AA, Quality and Balanced on one swapchain.
The default is 75 inputs per phase. Set `WF_CUBE_FRAMES_PER_PROFILE` to change it
and allow enough time with `WF_CUBE_SECONDS`. The probe drains each phase and
checks the HUD captures, generated frames and both DXGI counters. Confirm
`NATIVE_MODEL_PRESET` and `FG_GAME_CONTEXT` in the log for each phase.

For timing diagnostics, set `METAL_FG_PRESENT_LOG` to a new absolute Windows
CSV path in a diagnostic build. Each row timestamps the return from a game
Present call. DXGI totals are sampled every half second without draining
the queue. Empty fields mean no sample or an unsuccessful query, as indicated
by the HRESULT columns. Measure output intervals separately with
`MTL_HUD_ENABLED=1 MTL_HUD_LOG_ENABLED=1` and the [Metal HUD console log](https://developer.apple.com/documentation/xcode/monitoring-your-metal-apps-graphics-performance/).

With `WF_FG_DIAGNOSTIC_CAPTURE` and AMD queue capture enabled, the experimental
`METAL_FG_AMD_PACING=even` setting asks the AMD swapchain to use zero safety
margin and variance correction. Check for `FG_PACING mode=even rc=0` and measure
both input rate and presentation intervals. This can increase time spent in
Present. Leave the variable unset for the SDK defaults.

## Upstream references

The SDK submodule points to
[AMD FidelityFX SDK 2.4.0](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/tree/v2.4.0).
AMD's [FSR SDK documentation](https://gpuopen.com/manuals/fsr_sdk/) describes
the upstream techniques. For the separate FG work, see the
[Frame Generation API](https://gpuopen.com/manuals/fsr_sdk/techniques/frame-interpolation-api/)
and [swapchain and UI composition](https://gpuopen.com/manuals/fsr_sdk/techniques/frame-interpolation-swap-chain/).
This project implements a subset of the techniques in AMD's SDK.

## License

The project's original implementation uses [GPL-3.0-only](../LICENSE).
Third-party sources retain their upstream notices in
[THIRD-PARTY-NOTICES.txt](../licenses/THIRD-PARTY-NOTICES.txt). No AMD binaries,
game files or model assets are distributed here.
