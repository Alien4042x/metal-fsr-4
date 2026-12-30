# Grounded 2 on Steam Native

Tested on game 0.6.0.5 Rel 3235807 (Steam 2661300), Wine 12.0-rc3,
Apple CrossArchitecture and D3DMetal at 3440 × 1440.

## Frame generation

In this build the launcher switches alone created an AMD swapchain. To
request interpolation from the Unreal plugin, close the game and add the
following setting to the existing game profile in the Wine prefix, under
`%LOCALAPPDATA%\Augusta\Saved\Config\Windows\Engine.ini`.

```ini
[SystemSettings]
r.FidelityFX.FI.Enabled=1
```

If the section exists, edit its key in place. Keep the rest of the file
and its original permissions. Restart the game. Restore the prior value or
remove the added line to undo the change. The test used a temporary copy.
This option affects Grounded 2 and is not a global Wine setting.

With the same launcher and FSR profile, enabling the option added effect
creation (0x20001), enabled configuration and game-issued generation
commands. The present callback reported both generated and original frames.
A swapchain alone (0x30006) does not show this. The game specifies a null
generation callback and submits interpolation itself. The current bridge
keeps the original AMD provider for this path. These observations establish
neither Metal FG 4.0.2 execution nor a measured improvement over FSR 3.1.

## Reproducing image instability

Start directly in Ultra Performance with FSR selected, then load a scene
with a blade of grass between the player and camera. Compare the same
camera position after Performance → Ultra Performance and Quality → Ultra
Performance. Record the graphics preset separately from the FSR preset.
Look at the ground, shadows and the foliage transparency pattern in motion.

At 3440 × 1440 the game requests 1147 × 480 while depth and motion use
1148 × 480. The extra column is outside the viewport. The copy must use
the actual plane footprint and Metal must sample the logical viewport.
The Lite shader compensates for changes in pre-exposure. Invalidating
history on every such change can discard almost every frame in a scene.
Keep resets for camera cuts, logical resizes and interrupted native work.

Check the actual provider after each change. The game can reuse a larger
context, switch between R11G11B10_FLOAT and RGBA16_FLOAT, and request
2294 × 961 for Quality. A menu selection or the FPS counter alone cannot
identify the active provider. Use the FSR route, native frame completion,
and paired present callbacks as separate checks.

## Local regression results

Both runs used game-controlled FG. Compare the first 240 completed native
frames starting at the gameplay camera cut (1147 × 480, FOV 1.02478).
The older bridge logged 238 history resets. The updated bridge logged one,
at the camera cut. The latter run completed 11,440 native frames across
Ultra Performance → Performance → Ultra Performance → Performance → Ultra
Performance. It used the original provider on an auxiliary call at startup
and for two calls when the larger context appeared. The next three size
changes reused that context, with one reset per change. This comparison
checks history retention. Camera motion and scene content were uncontrolled.

Run `python3 experimental/fsr412/verify_padding.py /path/to/metal-fsr4.dylib`
on Apple silicon with NumPy and an embedded Lite build with packed input.
This tests 18 size and layout combinations, exposure changes, eight preset
selections on persistent buffers and equivalent colors alternating between
the two color formats. Quality and Balanced passed these GPU checks.
The updated game session exercised Performance and Ultra Performance.

## Moving foliage

With FG active, the edges of a moving yellow grass head alternated between
sharp and soft while a nearby lamp stayed stable. The game supplied motion
vectors and two R8 masks (reactive and composition). The Lite prepass reads
motion and depth but has no mask inputs. The trace records mask descriptors
only. A recording alone cannot label each frame as generated or original.

The follow-up run used the same test app and Ultra Performance without the
FI override. The forwarder logged a swapchain, with no interpolation context,
generation commands or generated presents. Metal completed 3,418 frames,
including 827 starting at the gameplay camera cut. History reset once in
that part of the run. The player still saw the grass deform. There was no
second recording to compare the alternating sharpness. FG is therefore
unnecessary to reproduce the reported deformation, but it may affect the
alternation.

In a second run without FI, the game started with an empty RendererSettings
section in place of the custom Engine.ini. The original file was restored
after renderer initialization. The player reported the same deformation.
Metal completed 4,309 frames. All sampled sizes, including the gameplay
samples, were 1147 × 480. This comparison covers Ultra Performance only.
It does not establish which individual settings the engine applied.

The player also reported deformation in Performance and stable foliage in
Balanced and Quality. The earlier game trace requested all four sizes,
but its Metal completion samples covered only Performance and Ultra
Performance. The updated game runs did not exercise the higher presets.
The earlier comparison therefore cannot isolate resolution from provider
selection.

In a synthetic test using the same Lite library, a thin moving target was
compared with a supersampled reference for 36 frames after 12 warm-up frames.
The metric below is the mean absolute change in reconstruction error between
consecutive frames, normalized to foreground contrast. Lower is better.

| Input | Correct motion | Zero motion |
| --- | ---: | ---: |
| Ultra Performance 1147 × 480 | 0.02045 | 0.02762 |
| Performance 1720 × 720 | 0.01536 | 0.02188 |
| Balanced 2024 × 848 | 0.01337 | 0.01915 |
| Quality 2294 × 961 | 0.01264 | 0.01755 |

Lower input resolution increased the error even with correct motion. Zero
motion increased it in every preset. Neither observation establishes which
inputs the grass received in the game. Compare Performance → Balanced →
Performance in one fixed shot, verifying the active provider and motion
samples at each size before changing engine settings.

### Measuring motion at the crosshair

For private tests only, add `--motion-probe` to a `build_cube.py` invocation
with `--kcd --packed-input`. It samples the first 12 frames of each 120-frame
block on the D32S8 path. Aim 10 to 210 display pixels below a moving object
against a distant static background at 3440 × 1440. Hold the camera still.
The 160-pixel-wide sample window straddles the horizontal center.

`LITE_MOTION` reports a split at the midpoint of the observed inverted depth
range. Check for two populated depth groups, valid vectors, stable background
and no reset. Discard samples where the target crosses the window boundary
or another nearby object enters it. The split is a heuristic. A flat depth
range reports `split=0` and cannot distinguish the two groups.

Compare horizontal motion of the nearer centroid (`near_x`) across consecutive
frames with the current-to-previous vector (`near_mv`) in display pixels.
A right-moving target should generally have negative X velocity. The moving
counts use a speed threshold of 0.125 display pixels per frame. A moving
silhouette with persistently negligible velocity warrants investigating
vertex animation. The [AMD Unreal plugin guide](https://gpuopen.com/learn/ue-fsr/)
documents `r.FidelityFX.FSR.ForceLandscapeHISMMobility` for instanced landscape
meshes with world position offset. Its applicability to this grass asset
and its effective in-game value are unknown. No velocity override was applied.
