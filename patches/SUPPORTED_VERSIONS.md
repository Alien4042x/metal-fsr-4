# Wine support

These patches target Wine 12.0-rc3 with the graphics runtime resolver
from the [prerequisites](https://github.com/Alien4042x/hedera-patches/tree/main/fg-4.0.2).
The [adapter patch](amdxc64.patch) adds the standalone build in
`dlls/amdxc64/`. The [DXGI patch](process-dxgi-proxy.patch) adds the
ARM64EC import hook in `dlls/ntdll/loader.c` and keeps the lookup in
`dlls/ntdll/amdfsr4_proxy.h`.

Apply the [FidelityFX patch](fidelityfx-providers.patch) after the DXGI
patch and rebuild the Unix side of ntdll too. With matching PE adapters
in `lib/wine`, an x64 game on D3DMetal can use `Enabled_Metal_FSR4=1` and
`Enabled_Metal_FG=1` from a terminal. Wine checks the requested DLL at load
time. Explicit Wine DLL overrides retain priority. A Windows client must
inherit the switches at startup and pass its environment to the game.

The optional [terminal packaging patch](https://github.com/Alien4042x/hedera-patches/blob/main/packaging/0003-fidelityfx-terminal.patch)
selects bundled D3DMetal when an effect is requested without a selected
backend. It respects an explicit backend and a custom runtime path.
Other Wine builds need their own working D3DMetal configuration.

With D3DMetal and `Enabled_Metal_FG=1`, Wine checks the active import chain
when resolving a bare `dxgi.dll` request. One application module must import
DXGI, D3D12 and the FidelityFX DX12 loader or upscaler together. A separate
FG or swapchain import takes precedence. An inherited switch alone cannot
redirect a launcher or helper. Explicit backend paths keep their normal route.

This check runs during import resolution. It cannot replace DXGI that has
already loaded. Games that load FidelityFX later can still use their own
AMD FG through the FidelityFX adapters. A compatible generation callback
is required for the native upgrade. Rebuild Wine after changing the patch.
