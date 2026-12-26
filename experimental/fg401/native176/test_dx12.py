"""Replay saved full-graph timer records to exercise the DX12 parser offline."""
from pathlib import Path
import re
import statistics
import sys
from dx12 import analyze
from generate import need


def check(log):
    hz = int(re.search(r"^FG401_GPU_HZ (\d+)", log, re.M)[1])
    samples = re.findall(r"^FG401_GPU frame=(\d+) start=(\d+) end=(\d+)", log, re.M)[:32]
    need(len(samples)==32, "insufficient fixture")
    lines = ["DX176 DEVICE fixture", f"DX176 READY hz={hz} grid=14,90,1 bytes=232915648"]
    values = []
    for i, start, end in samples:
        values.append(1000 * (int(end) - int(start)) / hz)
        lines.append(f"DX176 SAMPLE i={i} start={start} end={end} wall_ms={values[-1]+1:.9f} different=0")
    lines.append("DX176 PASS verified=32 timed=24")
    data = "\r\n".join(lines)
    report = analyze(data)
    need(report["gpu_ms"]["median"] == statistics.median(values[8:]), "wrong median")
    for old, new in [(f"hz={hz}", "hz=0"), ("verified=32", "verified=30"), ("i=22 ", "i=23 "),
                     ("different=0", "different=1"), ("grid=14", "grid=0"), ("DX176 DEVICE fixture", ""),
                     ("wall_ms=", "wall_ms=0.000 "), (lines[5], lines[5].replace(samples[3][2],samples[3][1])),
                     (lines[4],lines[4].replace(samples[2][1], samples[1][1])),
                     (lines[3], re.sub(r"wall_ms=\S+", "wall_ms=1.000", lines[3]))]:
        try:
            analyze(data.replace(old,new))
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid {old}")
    print("PASS DX12 offline parser checks")


if __name__ == "__main__":
    check(Path(sys.argv[1]).read_text(errors="replace"))
