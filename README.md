# Metal FSR 4

Metal FSR 4 brings AMD’s neural upscaling and frame generation to Direct3D 12
games running through Wine and D3DMetal on Apple silicon. The project translates
AMD shader workloads for Apple GPUs and connects them to a game’s render loop.

**Does it use MetalFX?** No. Metal is the graphics and compute API we use to run
the shaders. AMD supplies the FSR model and frame generation algorithms. This
project supplies the shader translation, Metal kernels, D3D12 resource transfers
and DXGI integration. The [standalone upscaler test](experimental/fsr412/probe.mm)
fails if it detects the MetalFX framework.

## How a frame gets to the screen

1. **Upscale the scene.** The game supplies color, depth and motion vectors.
   The [importer](experimental/fsr412/lite.py) reads AMD’s `FSR4L-i8` model
   and translates its shader modules. Our [Metal matrix kernels](experimental/fsr412/matrix.py)
   handle four passes of the network.
2. **Keep the HUD separate.** The [DXGI bridge](src/dxgi/game_adapter.hpp)
   captures the scene before the game draws its interface. A
   [camera observer](experimental/fg401/game/camera_probe.hpp) reads the current
   view in Kingdom Come: Deliverance II (KCD2).
3. **Generate and present.** AMD Frame Generation uses the scene and motion
   data to produce an intermediate frame. The bridge provides the HUD reference
   and schedules presentation of the generated and original frames.

## Tested configuration

| Component | Version or configuration |
| --- | --- |
| [AMD FSR SDK](https://github.com/GPUOpen-LibrariesAndSDKs/FidelityFX-SDK/tree/v2.4.0) | 2.4.0 |
| Upscaling | FSR 4.1.2 Lite, INT8 |
| Frame generation | AMD ML Frame Generation 4.0.2 |
| Swapchain | AMD 3.1.7 with software frame pacing |
| Test hardware | Apple M4 Pro, Wine and D3DMetal |
| Test scenes | [Cube](experimental/cube/) and KCD2 through Windows Steam |

In a 24-second walk through town at 3440 × 1440 on Performance, KCD2 rendered
**25.7 original FPS**. Each of the 618 originals had a generated frame.
Apple’s Metal HUD reported **51.5 FPS**. Input still felt delayed in busy
scenes. Generated frames improve visual motion without adding another game
update or mouse sample.

This is an experimental integration. The camera and HUD capture paths have
been tested in KCD2. Other games may need different capture points. Current
work focuses on input response, consistent frame spacing and image quality
during fast camera turns.

## Working with the source

```sh
git clone --recurse-submodules https://github.com/Alien4042x/metal-fsr-4.git
cd metal-fsr-4
```

The repository pins the AMD SDK as a Git submodule. Building the tested
configuration also requires local model inputs, translated shaders, a matching
native library and a compatible Wine runtime. There is no ready-to-install
game package in this repository.

- [Build inputs and test procedures](docs/engineering.md#testing-412-lite-in-kcd2)
- [SDK 2.4.0 game test and results](docs/engineering.md#sdk-240-in-kcd2)
- [Known issues](docs/engineering.md#known-issues) and [roadmap](docs/engineering.md#roadmap)
- [Source layout](docs/engineering.md#code-layout) and [engineering notes](docs/engineering.md)

## License

The original project code is licensed under [GPL-3.0-only](LICENSE).
See [third-party notices](licenses/THIRD-PARTY-NOTICES.txt) for upstream components.
