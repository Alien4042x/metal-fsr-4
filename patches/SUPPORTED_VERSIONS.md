# Wine support

These patches target Wine 12.0-rc3 with the graphics runtime resolver
from the [prerequisites](https://github.com/Alien4042x/hedera-patches/tree/main/fg-4.0.2).
The [adapter patch](amdxc64.patch) registers `dlls/amdxc64/` in Wine's
normal build and install targets. Apply it before configuring Wine unless
the Hedera builder has already applied it. Wineboot installs the ARM64X
builtin in system32 on Apple silicon. Use `wineboot.exe -u` with the target
prefix when updating an older installation. The rebuilt DXGI proxy uses
the private x64 adapter for prefixes without the builtin.
The [DXGI patch](process-dxgi-proxy.patch) adds the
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
when resolving a bare `dxgi.dll` request. Wine checks normal and delay
imports without loading delayed DLLs. A renderer qualifies when it imports
DXGI, D3D12 and the FidelityFX DX12 loader or upscaler.

Some engines load graphics plugins before the renderer. A plugin that imports
DXGI directly and delay-loads D3D12 can also qualify if Wine has already
initialized both its FidelityFX loader and upscaler in the plugin directory.
An already loaded FG or swapchain provider prevents this early selection.
Separate FG or swapchain imports in the active chain keep presentation with
the game. Explicit backend paths keep their normal route.

Loading FidelityFX after DXGI is bound does not replace the existing swapchain.
Wine can still select the upscaler and game-controlled FG adapters when those
libraries load. Upgrading FG requires a compatible generation
callback, camera data and a supported swapchain. Rebuild Wine after
changing the patch.
