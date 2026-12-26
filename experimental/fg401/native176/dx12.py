"""Measure the pinned D3DMetal translation of pass 176 in a fresh Wine prefix."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import tempfile

from benchmark import verify_inputs
from generate import DXIL, OUT, need, sha
from probe import SPECS, checked, win


def analyze(text):
    lines = [line for line in text.splitlines() if line.startswith("DX176 ")]
    need(len(lines) == 35 and lines[-1] == "DX176 PASS verified=32 timed=24", "incomplete DX12 run")
    need(lines[0].startswith("DX176 DEVICE ") and lines[0][13:].strip(), "missing adapter")
    ready = re.fullmatch(r"DX176 READY hz=([1-9]\d*) grid=14,90,1 bytes=232915648", lines[1])
    need(ready, "dispatch mismatch")
    hz = int(ready[1])
    previous = 0
    gpu, wall = [], []
    for i, line in enumerate(lines[2:-1]):
        match = re.fullmatch(rf"DX176 SAMPLE i={i} start=(\d+) end=(\d+) wall_ms=(\d+\.\d+) different=0", line)
        need(match, "sample order or output mismatch")
        start, end = int(match[1]), int(match[2])
        elapsed = float(match[3])
        ms = 1000 * (end - start) / hz
        need(previous < start < end and 0 < elapsed < 10000 and ms <= elapsed + 0.1, "invalid GPU interval")
        previous = end
        if i >= 8:
            gpu.append(ms)
            wall.append(elapsed)

    def report(values):
        return dict(n=len(values), median=statistics.median(values), mean=statistics.mean(values),
                    min=min(values), max=max(values), p95=sorted(values)[22])

    marker = any("[D3DMetal:" in line and "ID3D12GraphicsCommandListMPL::SetMarker" in line
                 for line in text.splitlines())
    return dict(adapter=lines[0][13:], frequency=hz, verified_dispatches=32, different_bytes=0,
                d3dmetal_marker_observed=marker,
                gpu_ms=report(gpu), submit_to_fence_ms=report(wall))


def run(wine, server, runtime, exe, shader, capture, dest):
    prefix = dest / "prefix"
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "PATH") if k in os.environ}
    env.update(WINEPREFIX=str(prefix), WINE_X64_TRANSLATOR="apple", WINEUSYNC="1",
               GRAPHICS_BACKEND="d3dmetal", D3DMETAL_RUNTIME_DIR=str(runtime), MTL_HUD_ENABLED="0",
               WINEDEBUG="-all,err+all", WINEDLLOVERRIDES="mscoree,mshtml,winedbg.exe,winemenubuilder.exe=")
    try:
        for name, command in [("boot", [wine, "wineboot.exe", "-i"]), ("dx12", [wine, exe, win(shader)])]:
            with (dest / (name + ".log")).open("wb") as stream:
                subprocess.run(command, cwd=capture, env=env, stdin=subprocess.DEVNULL,
                               stdout=stream, stderr=subprocess.STDOUT, timeout=100, check=True)
    finally:
        if prefix.is_dir() and not prefix.is_symlink():
            for opt in ("-k", "-w"):
                subprocess.run([server, opt], env=env, timeout=20, check=True)
            shutil.rmtree(prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    capture = args.capture.resolve(strict=True)
    _, data = verify_inputs(OUT / "loops", capture)
    spec = next(row for row in SPECS["shaders"] if row["id"] == 176)
    need(spec["sha256"] == DXIL, "unexpected shader identity")
    shader = checked(capture / "fixture/fg401-shaders" / spec["lowered_file"], spec["lowered_sha256"])
    need(shader.stat().st_size == 926044, "incorrect translated size")
    config = json.loads((OUT.parent / "inputs.json").read_text())
    wine, server = [Path(config["runtime"]) / "bin" / name for name in ("wine", "wineserver")]
    runtime = Path(config["d3dmetal"]).resolve(strict=True)
    exe = OUT / "dx12.exe"
    need(all(p.is_file() for p in (wine, server, exe)), "missing Wine or probe binary")
    print("DX12 input, shader and full capture verified", flush=True)
    if not args.run:
        return
    dest = Path(tempfile.mkdtemp(prefix="dx12-", dir=OUT))
    print(dest, flush=True)
    run(wine, server, runtime, exe, shader, capture, dest)
    result = analyze((dest / "dx12.log").read_text(errors="replace"))
    print(json.dumps(result, indent=2))
    result.update(capture=capture.name, inputs=data, shader=spec, executable_sha256=sha(exe.read_bytes()))
    (dest / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
