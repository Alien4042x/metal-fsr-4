#!/usr/bin/env python3
"""Run a command with the experimental Metal FSR upscaler in its environment."""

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
ORIGINAL = "wf_original_fidelityfx_loader_dx12.dll"


def windows_path(path, drive="Z:"):
    value = str(path)
    if any(character in value for character in "|\\\r\n"):
        raise ValueError(f"Path cannot be represented in the loader map: {path}")
    return drive + "\\" + str(path).lstrip("/").replace("/", "\\")


def installed_loaders(root, system_root):
    def fail(error):
        raise error

    for folder, directories, files in os.walk(root, onerror=fail):
        parent = Path(folder)
        if parent == system_root:
            directories[:] = [name for name in directories if name.casefold() != "windows"]
        for name in files:
            if name.casefold() == LOADER:
                yield parent / name


def stage_original(loader, cache):
    files = sorted(path for path in loader.parent.iterdir()
                   if path.is_file() and path.name.lower().startswith("amd")
                   and path.suffix.lower() == ".dll")
    # Keep a versioned copy so a running Steam session keeps its original provider.
    inputs = [(str(path), path.stat()) for path in files]
    identity = [(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) for path, stat in inputs]
    destination = cache / hashlib.sha256(repr(identity).encode()).hexdigest()
    if not (destination / ORIGINAL).is_file():
        staging = Path(tempfile.mkdtemp(prefix="staging-", dir=cache))
        try:
            for path in files:
                name = ORIGINAL if path == loader else path.name
                shutil.copyfile(path, staging / name)
            try:
                staging.rename(destination)
            except OSError:
                if not (destination / ORIGINAL).is_file():
                    raise
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    return destination / ORIGINAL


def launch_environment(args):
    env = dict(os.environ)
    prefix = (args.bottle or Path(env.get("WINEPREFIX", Path.home() / ".wine"))).resolve()
    drive_c = prefix / "drive_c"
    root = args.game.resolve() if args.game else drive_c
    if not root.is_dir():
        raise ValueError(f"Game or bottle directory does not exist: {root}")
    if (prefix / "dosdevices/z:").resolve() != Path("/"):
        raise ValueError(f"Wine prefix needs its standard Z: mapping: {prefix}")

    dll_path = args.package.resolve() / "lib/wine"
    library = (args.library or args.package / "lib/metal-fsr4.dylib").resolve()
    apple_translation = env.get("WINE_X64_TRANSLATOR") == "apple"
    architectures = ["x86_64-windows"]
    if apple_translation:
        architectures.append("aarch64-windows")
    for architecture in architectures:
        if not (dll_path / architecture / LOADER).is_file():
            raise ValueError(f"Provider is missing for {architecture}: {dll_path}")
    if not library.is_file() or ":" in str(dll_path):
        raise ValueError(f"Invalid Metal library or Wine provider path: {library}, {dll_path}")
    if apple_translation and subprocess.run(["/usr/bin/lipo", "-verify_arch", "arm64", library],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise ValueError("Apple CrossArchitecture needs an arm64 Metal dylib. Supply it with --library.")

    loaders = sorted(installed_loaders(root, drive_c))
    if not loaders:
        raise ValueError(f"No {LOADER} found under {root}")
    cache = prefix / ".fsr4-env" if args.prefix_cache else PROJECT / ".local/fsr4-env"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    entries = []
    for loader in loaders:
        original = windows_path(stage_original(loader, cache))
        entries.extend((windows_path(loader), original))
        if loader.is_relative_to(drive_c):
            entries.extend((windows_path(loader.relative_to(drive_c), "C:"), original))

    mapping = "|".join(entries)
    if len(mapping.encode("utf-16-le")) >= 32767 * 2:
        raise ValueError("Too many providers for a Wine environment. Use the game scope.")
    env.pop("METAL_FSR4_ORIGINAL_LOADER", None)
    env.update(WINEPREFIX=str(prefix), Enabled_Metal_FSR4="1",
               METAL_FSR4_LIBRARY="\\??\\" + windows_path(library),
               METAL_FSR4_ORIGINAL_LOADER_MAP=mapping,
               WINEDLLPATH=os.pathsep.join(value for value in (str(dll_path), env.get("WINEDLLPATH")) if value),
               WINEDLLOVERRIDES=";".join(value for value in
                                       (env.get("WINEDLLOVERRIDES"), LOADER.removesuffix(".dll") + "=b,n") if value))
    return env, len(loaders)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--game", type=Path, help="directory of one game, using the current WINEPREFIX")
    scope.add_argument("--bottle", type=Path, help="Wine prefix with games in drive_c")
    parser.add_argument("--package", type=Path, default=PROJECT / "release")
    parser.add_argument("--library", type=Path, help="native Metal dylib matching the Wine process architecture")
    parser.add_argument("--prefix-cache", action="store_true",
                        help="stage the original DLLs inside a disposable Wine prefix")
    parser.add_argument("--check", action="store_true", help="prepare and check the environment without starting the command")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command and not args.check:
        parser.error("supply a launch command after --, or use --check")
    try:
        env, count = launch_environment(args)
        if args.check:
            print(f"Metal FSR environment prepared for {count} original loader(s).")
        else:
            os.execvpe(command[0], command, env)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
