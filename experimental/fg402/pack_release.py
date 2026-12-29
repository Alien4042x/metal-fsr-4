#!/usr/bin/env python3
"""Build FG 4.0.2 with both shader sets embedded in the Metal library."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import struct
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[2]
FG = "fg-4.0.2/"
NATIVE = "metal-fg.dylib"
PE_FILES = ("amd_fidelityfx_framegeneration_dx12.dll", "amdxc64.dll")
PASSES = {*range(2, 149), *range(154, 189)}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def load_assets(archive):
    proof = json.loads(archive.read("verification.json"))
    inputs = proof["files"]
    require(set(inputs) == {name for name in archive.namelist() if name.startswith(FG)},
            "Expected the verified loose-file package")
    metal = {}
    dxil = {}
    for name, sha in inputs.items():
        data = archive.read(name)
        require(digest(data) == sha, f"Shader package digest mismatch for {name}")
        path = PurePosixPath(name)
        if path.suffix == ".metal":
            index = int(path.stem)
            require(index in PASSES and index not in metal, f"Unexpected Metal shader {name}")
            data.decode("utf-8")
            metal[index] = data
        elif path.parent.as_posix() == FG + "fg401-shaders" and path.suffix == ".bin":
            require(len(path.stem) == 64 and path.stem not in dxil and
                    len(bytes.fromhex(path.stem)) == 32 and path.stem == path.stem.lower(),
                    f"Unexpected DXIL shader {name}")
            dxil[path.stem] = data
    require(set(metal) == PASSES and len(dxil) == 78, "Incomplete packed shader sets")
    return metal, dxil


def build_libraries(temporary, metal, dxil):
    sdk = ROOT / "src/vendor/fsr-sdk"
    lock = json.loads((ROOT / "src/vendor/fsr-sdk-2.4.0-lock.json").read_text())
    for path, sha in lock["files"].items():
        if path.endswith(".h"):
            require(digest((sdk / path).read_bytes()) == sha, f"SDK header mismatch for {path}")
    sources = temporary / "fg-metal.plist"
    sources.write_bytes(plistlib.dumps({str(key): data for key, data in metal.items()},
                                      fmt=plistlib.FMT_BINARY))
    shaders = temporary / "fg-dxil.bin"
    with shaders.open("xb") as file:
        file.write(b"FGDXIL01")
        for key, data in sorted(dxil.items()):
            file.write(key.encode("ascii"))
            file.write(struct.pack("<I", len(data)))
            file.write(data)
    native = temporary / NATIVE
    subprocess.run(["xcrun", "clang++", "-fobjc-arc", "-std=c++17", "-O3",
                    "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-dynamiclib",
                    "-framework", "Foundation", "-framework", "Metal",
                    "-install_name", "@rpath/" + NATIVE,
                    "-DTAIL_GAME_CACHE", "-DTAIL_CUBE_PINNED", "-DWF_FG402_CUBE",
                    "-DWF_FG402_PREPARE_NEXT", "-DWF_FG_PACKED_ASSETS",
                    ROOT / "experimental/fg401/tail/metal.mm", "-o", native,
                    "-Xlinker", "-sectcreate", "-Xlinker", "__DATA_CONST",
                    "-Xlinker", "__fg_metal", "-Xlinker", sources,
                    "-Xlinker", "-sectcreate", "-Xlinker", "__DATA_CONST",
                    "-Xlinker", "__fg_dxil", "-Xlinker", shaders], check=True)
    proxy = temporary / "dxgi.dll"
    compiler = os.environ.get("MINGW_CXX", Path.home() / "llvm-mingw/bin/x86_64-w64-mingw32-clang++")
    subprocess.run([compiler, "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                    "-shared", "-static", "-static-libstdc++", "-static-libgcc",
                    "-DUNICODE", "-D_UNICODE", "-DWF_FG_DIAGNOSTIC_CAPTURE", "-DWF_FG401_GAME",
                    "-DWF_FG401_ASYNC", "-DWF_FG402_TAIL_PAIR", "-DWF_FG402_TAIL_FIXED",
                    "-DWF_FG_PACKED_ASSETS", "-DWF_FG402_CUBE", "-I", sdk,
                    "src/dxgi/proxy.cpp", "src/dxgi/exports.def", "-o", proxy,
                    "-ld3d12", "-ldxgi", "-ldxguid", "-ld3dcompiler", "-lbcrypt"], cwd=ROOT, check=True)
    return native, proxy


def package(original, destination):
    require(not destination.exists() and not destination.is_symlink(), "Use a fresh output ZIP")
    with ZipFile(original) as archive, tempfile.TemporaryDirectory(
            dir=destination.parent, prefix=".fg-pack-") as name:
        temporary = Path(name)
        metal, dxil = load_assets(archive)
        # Loose packages predate automatic routing and include an older Wine patch.
        readme = """# AMD Frame Generation 4.0.2

Use the matching Metal FSR 4 adapters and a patched Wine build with D3DMetal.
Install the entire `fg-4.0.2/` directory under the runtime's `lib/wine/`.
Keep the provider in this directory separate from the Wine adapter with the
same name. The shaders are embedded in `metal-fg.dylib`.

Set `Enabled_Metal_FG=1` to request AMD FG 4.0.2 on supported configurations.
For games with their own AMD FG option, also enable it in the game.
Games that dispatch interpolation without a generation callback keep their own FG.
The dedicated DXGI profile is required for games that never request AMD FG.
Set `Enabled_Metal_FSR4=1` separately to request FSR 4.1.2 upscaling.
Setting either switch to `0` preserves the game's choice for that feature.

[Setup and Wine prerequisites](https://github.com/Alien4042x/metal-fsr-4/blob/main/docs/build.md#amd-frame-generation-add-on)
"""
        native, proxy = build_libraries(temporary, metal, dxil)
        assets = {FG + file.name: file.read_bytes() for file in (native, proxy)}
        assets.update({FG + file: archive.read(FG + file) for file in PE_FILES})
        proof = dict(layout="embedded-shaders", generation="AMD FG 4.0.2", swapchain="3.1.7",
                     embedded_metal=len(metal), embedded_dxil=len(dxil),
                     files={key: digest(data) for key, data in sorted(assets.items())})
        draft = temporary / "package.zip"
        with ZipFile(draft, "w", compression=ZIP_DEFLATED) as result:
            for entry in ("LICENSE",
                          *(entry for entry in archive.namelist() if entry.startswith("licenses/"))):
                result.writestr(entry, archive.read(entry))
            result.writestr("README.md", readme)
            result.writestr("verification.json", json.dumps(proof, indent=2) + "\n")
            for key, data in assets.items():
                result.writestr(key, data)
        with ZipFile(draft) as result:
            require(result.testzip() is None, "Packed ZIP failed its CRC check")
        os.link(draft, destination)
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_zip", type=Path)
    parser.add_argument("output_zip", type=Path)
    args = parser.parse_args()
    package(args.original_zip.resolve(strict=True), args.output_zip.absolute())
