#!/usr/bin/env python3
"""Run a command with Metal FSR upscaling, AMD frame generation, or both."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
LOADER = "amd_fidelityfx_loader_dx12.dll"
UPSCALER = "amd_fidelityfx_upscaler_dx12.dll"
ORIGINAL = "wf_original_fidelityfx_loader_dx12.dll"
FG = "amd_fidelityfx_framegeneration_dx12.dll"
ORIGINAL_FG = "amd-fg-original.dll"


def windows_path(path, drive="Z:"):
    value = str(path)
    if any(character in value for character in "|\\\r\n"):
        raise ValueError(f"Path cannot be represented in the loader map: {path}")
    return drive + "\\" + str(path).lstrip("/").replace("/", "\\")


def installed_providers(root, system_root):
    def fail(error):
        raise error

    for folder, directories, files in os.walk(root, onerror=fail):
        parent = Path(folder)
        if parent == system_root:
            directories[:] = [name for name in directories if name.casefold() != "windows"]
        by_name = {name.casefold(): name for name in sorted(files)}
        # A standalone FidelityFX loader keeps its companion upscaler native.
        entry = by_name.get(LOADER) or by_name.get(UPSCALER)
        # A combined loader already owns FG. Intercept a direct FG import
        # only when that loader is absent, never at both layers.
        fg = by_name.get(FG) if LOADER not in by_name else None
        if entry or fg:
            yield (parent / entry if entry else None, parent / fg if fg else None)


def stage_original(loader, cache, *, include_compilers=False, direct_fg=None):
    files = sorted(path for path in loader.parent.iterdir()
                   if path.is_file() and path.suffix.lower() == ".dll"
                   and (path.name.lower().startswith("amd") or
                        (include_compilers and path.name.lower() in {"dxcompiler.dll", "dxil.dll"})))
    # Keep a versioned copy so a running Steam session keeps its original provider.
    inputs = [(str(path), path.stat()) for path in files]
    identity = [(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) for path, stat in inputs]
    cache_key = identity if loader.name.casefold() == LOADER else (loader.name, identity)
    if direct_fg:
        cache_key = (cache_key, ORIGINAL_FG)
    destination = cache / hashlib.sha256(repr(cache_key).encode()).hexdigest()
    expected = ORIGINAL_FG if loader == direct_fg else ORIGINAL
    if not (destination / expected).is_file():
        staging = Path(tempfile.mkdtemp(prefix="staging-", dir=cache))
        try:
            for path in files:
                name = ORIGINAL_FG if path == direct_fg else ORIGINAL if path == loader else path.name
                shutil.copyfile(path, staging / name)
            try:
                staging.rename(destination)
            except OSError:
                if not (destination / expected).is_file():
                    raise
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    if direct_fg and not (destination / ORIGINAL_FG).is_file():
        raise ValueError(f"Missing original FG DLL in {destination}")
    return destination / expected


def aliases(path, drive_c):
    yield windows_path(path)
    if path.is_relative_to(drive_c):
        yield windows_path(path.relative_to(drive_c), "C:")


def override_safe(path):
    # Wine splits WINEDLLOVERRIDES at these characters, even inside quotes.
    return not any(char in path for char in " ;,=\t")


def direct_fg_overrides(args, env, fg, drive_c, single_game):
    paths = [path for path in aliases(fg, drive_c) if override_safe(path)]
    if paths:
        return [path + "=b,n" for path in paths]
    # Steam's Program Files path cannot be expressed as a Wine override.
    # Limit basename overrides to a single game, and explicitly exempt
    # the identically named native SDK provider inside that Wine runtime.
    command = getattr(args, "command", ())
    if command and command[0] == "--":
        command = command[1:]
    if args.game and single_game and command:
        program = shutil.which(command[0], path=env.get("PATH"))
        if program and Path(program).name in {"wine", "wine64", "wine-bin"}:
            sdk = Path(program).resolve().parents[1] / "lib/wine/fg-4.0.2" / FG
            if sdk.is_file() and override_safe(windows_path(sdk)):
                return [FG.removesuffix(".dll") + "=b,n", windows_path(sdk) + "=n"]
    print(f"Keeping the game's original FG, no scoped Wine override for {fg}", file=sys.stderr)
    return []


def mapped(entries):
    mapping = "|".join(entries)
    if len(mapping.encode("utf-16-le")) >= 32767 * 2:
        raise ValueError("Too many providers for a Wine environment. Use the game scope.")
    return mapping


def launch_environment(args):
    env = dict(os.environ)
    prefix = (args.bottle or Path(env.get("WINEPREFIX", Path.home() / ".wine"))).resolve()
    drive_c = prefix / "drive_c"
    root = args.game.resolve() if args.game else drive_c
    if not root.is_dir():
        raise ValueError(f"Game or bottle directory does not exist: {root}")
    if (prefix / "dosdevices/z:").resolve() != Path("/"):
        raise ValueError(f"Wine prefix needs its standard Z: mapping: {prefix}")

    package = args.package.resolve()
    lib_dir = package if (package / "wine").is_dir() else package / "lib"
    dll_path = lib_dir / "wine"
    library = (args.library or lib_dir / "metal-fsr4.dylib").resolve()
    fg_only = getattr(args, "fg_only", False)
    if fg_only or getattr(args, "fg", False):
        env["Enabled_Metal_FG"] = "1"
    fg_enabled = env.get("Enabled_Metal_FG") == "1"
    upscale = not fg_only and env.get("Enabled_Metal_FSR4", "1") == "1"
    if not fg_enabled and not upscale:
        env.update(WINEPREFIX=str(prefix), Enabled_Metal_FSR4="0")
        return env, 0
    if (upscale and not library.is_file()) or ":" in str(dll_path):
        raise ValueError(f"Invalid Metal library or Wine provider path: {library}, {dll_path}")
    providers = list(installed_providers(root, drive_c))
    # Standalone FG receives the game's native motion, camera and swapchain
    # directly. Do not intercept its sibling upscaler in an FG-only launch.
    if (not upscale and args.game and len(providers) == 1 and providers[0][1]
            and not env.get("METAL_FSR4_ORIGINAL_FG")):
        providers = [(None, providers[0][1])]
    loaders = sorted(loader for loader, _ in providers if loader)
    if not loaders and (upscale or not providers):
        raise ValueError(f"No FidelityFX entry DLL ({LOADER} or {UPSCALER}) found under {root}")
    direct = getattr(args, "direct", False)
    if direct and (not args.game or (len(providers) if fg_enabled else len(loaders)) != 1):
        raise ValueError("Direct launch needs a --game directory containing one FidelityFX entry point.")
    entry_points = sorted({loader.name.casefold() for loader in loaders})
    apple_translation = env.get("WINE_X64_TRANSLATOR") == "apple"
    architectures = ["x86_64-windows"]
    if apple_translation:
        architectures.append("aarch64-windows")
    for architecture in architectures:
        for entry in entry_points:
            if not (dll_path / architecture / entry).is_file():
                raise ValueError(f"Provider {entry} is missing for {architecture}: {dll_path}")
    if upscale and apple_translation and subprocess.run(["/usr/bin/lipo", "-verify_arch", "arm64", library],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise ValueError("Apple CrossArchitecture needs an arm64 Metal dylib. Supply it with --library.")

    cache = prefix / ".fsr4-env" if args.prefix_cache else PROJECT / ".local/fsr4-env"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    entries, fg_entries, overrides = [], [], []
    backend = env.get("GRAPHICS_BACKEND") or env.get("ACTIVE_GRAPHICS_BACKEND")
    # A combined loader owns its provider path.
    combined = args.game and any(path.name.casefold() == LOADER for path in loaders)
    standalone = (fg_enabled and backend == "d3dmetal" and not combined
                  and not env.get("METAL_FSR4_ORIGINAL_FG"))
    has_forwarder = all((dll_path / arch / FG).is_file() for arch in architectures)
    prepared = 0
    for loader, fg in providers:
        route = []
        if standalone and fg:
            if has_forwarder:
                route = direct_fg_overrides(args, env, fg, drive_c, len(providers) == 1)
            else:
                print(f"Keeping the game's original FG, missing {FG} adapter", file=sys.stderr)
        if not loader and not route:
            continue
        prepared += 1
        staged = stage_original(loader or fg, cache, include_compilers=direct,
                                direct_fg=fg if route else None)
        if loader:
            for path in aliases(loader, drive_c):
                entries.extend((path, windows_path(staged)))
        if route:
            for path in aliases(fg, drive_c):
                fg_entries.extend((path, windows_path(staged.with_name(ORIGINAL_FG))))
            overrides.extend(route)
    env.pop("METAL_FSR4_ORIGINAL_FG_MAP", None)
    if fg_entries:
        env["METAL_FSR4_ORIGINAL_FG_MAP"] = mapped(fg_entries)
    env.pop("METAL_FSR4_ORIGINAL_LOADER", None)
    env.pop("METAL_FSR4_ORIGINAL_LOADER_MAP", None)
    if entries:
        if direct:
            env["METAL_FSR4_ORIGINAL_LOADER"] = entries[1]
        else:
            env["METAL_FSR4_ORIGINAL_LOADER_MAP"] = mapped(entries)
    if not upscale:
        env.pop("METAL_FSR4_UPGRADE31", None)
        env.pop("METAL_FSR4_LIBRARY", None)
    elif getattr(args, "upgrade_31", False):
        env["METAL_FSR4_UPGRADE31"] = "1"
    if upscale:
        env["METAL_FSR4_LIBRARY"] = "\\??\\" + windows_path(library)
    env.update(WINEPREFIX=str(prefix), Enabled_Metal_FSR4="1" if upscale else "0",
               WINEDLLPATH=os.pathsep.join(value for value in (str(dll_path), env.get("WINEDLLPATH")) if value),
               WINEDLLOVERRIDES=";".join(value for value in (
                   env.get("WINEDLLOVERRIDES"), *overrides, *(entry.removesuffix(".dll") + "=b,n" for entry in entry_points)
               ) if value))
    return env, prepared


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--game", type=Path, help="directory of one game, using the current WINEPREFIX")
    scope.add_argument("--bottle", type=Path, help="Wine prefix with games in drive_c")
    parser.add_argument("--package", type=Path, default=PROJECT / "release",
                        help="directory containing lib/, or the lib/ directory itself")
    parser.add_argument("--library", type=Path, help="native Metal dylib matching the Wine process architecture")
    parser.add_argument("--direct", action="store_true", help="select the original DLL for a direct game EXE launch")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fg", action="store_true", help="also request AMD FG on supported D3DMetal games")
    mode.add_argument("--fg-only", action="store_true", help="request AMD FG and keep the game's upscaler")
    parser.add_argument("--upgrade-31", action="store_true", help="upgrade compatible requests that explicitly select FSR 3.1")
    parser.add_argument("--prefix-cache", action="store_true",
                        help="stage the original DLLs inside a disposable Wine prefix")
    parser.add_argument("--check", action="store_true", help="prepare and check the environment without starting the command")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.fg_only and args.upgrade_31:
        parser.error("--upgrade-31 requires upscaling")
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command and not args.check:
        parser.error("supply a launch command after --, or use --check")
    try:
        env, count = launch_environment(args)
        if args.check:
            print(f"Prepared Metal FSR environment for {count} provider location(s).")
        else:
            os.execvpe(command[0], command, env)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
