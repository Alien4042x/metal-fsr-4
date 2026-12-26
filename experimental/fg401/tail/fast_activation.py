"""M4 Pro experiment: feed the pinned FG 4.0.1 tiles from lane fragments."""
from hashlib import sha256
import re


PINS = {
    166: "6772c25d2799757d6c7856cb2ffa016ccbd80f7d6d938a3ce1b954dde670fee1",
    176: "add195439ad90a8014fbe6ae471e2bb40dfd1ade0bad63b1303db56fb71c16af",
    186: "f03242c7ae19922ae4a223c28ba6fefa24a7556c89e716d3987c52cc8414680b",
}
PASSES = tuple(PINS)
COORDS = """    // Adapted from MLX BaseMMAFrag<T,8,8>::get_coord. Copyright © 2024 Apple Inc.
    // MIT license, see experimental/mlx-fragment-store/LICENSE-MLX.txt.
    const uint row = ((waveLane >> 2) & 4) + ((waveLane >> 1) & 3);
    const uint col = ((waveLane >> 2) & 2) * 2 + (waveLane & 1) * 2;
    device const uchar *pixels = reinterpret_cast<device const uchar*>(scratch);"""
LOAD = re.compile(r" +simdgroup_load\(((?:act|acc)\d+)_([08])([08]), mma([BC]) .*")
BARRIER = "        simdgroup_barrier(mem_flags::mem_threadgroup);"


def coords(slot):
    # Two elements per 8x8, ordered 00, 08, 80, 88.
    return (slot // 4) * 8, (slot // 2 % 2) * 8 + slot % 2


def element(bank, slot):
    r, x = coords(slot)
    return f"{bank}_{r}{x & 8}.thread_elements()[{x & 1}]"


def unroll(match):
    """The first eight loops in 176 apply ReLU, the next four add the skip."""
    block = match[0]
    pairs = re.findall(r"(v\d+) = \(predecessor == \d+u \? (v\d+) :", block)
    selectors = re.findall(r"== \du \? (v\d+) :", "\n".join(
        line for line in block.splitlines() if line.count(" ? ") == 8))
    relu = " = max(" in block
    if len(pairs) != 8 or len(selectors) != (8 if relu else 16):
        raise ValueError("unexpected pointwise loop")
    lines = []
    for i, (dst, src) in enumerate(pairs):
        value = f"as_type<float>({src})"
        value = f"max({value}, 0.000000e+00)" if relu else f"as_type<float>({selectors[8+i]}) + {value}"
        lines.append(f"        {dst} = as_type<uint>({value});")
    return "\n".join(lines)


def convert(p: int, src: str) -> str:
    if sha256(src.encode()).hexdigest() != PINS.get(p):
        raise ValueError(f"unknown activation tile {p}")
    if p == 176:
        src = re.sub(r"    while \(true\) \{\n.*?\n    \}\n    \}", unroll, src, count=12, flags=re.S)
    # Only the final output still uses the original row-major lane mapping.
    # Preserve both barriers around each readback and all output mask logic.
    out = []
    staged = {"B": [], "C": []}
    packed = None
    readback = None
    for line in src.splitlines():
        if line.startswith("    threadgroup ") and "mmaResult" not in line:
            continue
        if "uint waveLane =" in line:
            out.extend((line, COORDS))
            continue
        if "fg401_decode_fp8((initializer[" in line:
            # Dead loads of A, already replaced with simdgroup_load(decoded).
            continue
        if " = initializer[" in line:
            name, base, offset = re.search(r"(v\d+) = initializer\[\(\(\((\w+) .*?waveLane \+ (\d+)u", line).groups()
            r, _ = coords(int(offset)//32)
            line = f"        {name} = initializer[({base} >> 2) + row + {r}u];"
        if "fg401_decode_fp8((scratch[" in line and "* 16 +" in line:
            name, base, offset = re.search(r"(v\d+) = .*?scratch\[\(\(\((\w+) .*?waveLane \+ (\d+)u", line).groups()
            r, x = coords(int(offset)//32)
            line = f"        {name} = as_type<uint>(fg401_decode_fp8(pixels[{base} + (col + {x}u)*16 + row + {r}u]));"
        if "uint off =" in line:
            packed = re.search(r"off = (\w+) .*?\* (\d+)u", line).groups()
            continue
        if "activationRows[" in line or "as_type<uchar4>(scratch[" in line:
            continue
        if m := re.fullmatch(r" +mma([BC])\[.*\] = (.*);", line):
            staged[m[1]].append(m[2])
            continue
        if m := LOAD.fullmatch(line):
            bank, r, c, kind = m.groups()
            # A tile row consumes four slots, a tile column two.
            start = (int(r)//8)*4 + (int(c)//8)*2
            for slot in (start, start+1):
                if kind == "B" and packed:
                    base, stride = packed
                    y, x = coords(slot)
                    value = f"fg401_activation(pixels[{base} + (col + {x}u)*{stride} + row + {y}u])"
                else:
                    value = staged[kind][slot]
                out.append(f"        {element(bank, slot)} = {value};")
            if start == 6:
                staged[kind].clear()
                if kind == "B":
                    packed = None
            continue
        if m := re.match(r" +simdgroup_store\(acc(\d+)_00,", line):
            bank = int(m[1])
            readback = f"acc{bank}" if p == 176 and bank < 14 else "final"
        if readback and readback != "final":
            if "simdgroup_store(" in line:
                continue
            if "mmaResult[" in line:
                name, offset = re.search(r"(v\d+) = .*?\(\((\d+)u \+ waveLane", line).groups()
                line = f"        {name} = as_type<uint>({element(readback, int(offset)//32)});"
        if line == BARRIER:
            keep = readback == "final"
            if readback and ("mmaResult[" in out[-1] or "thread_elements()" in out[-1]):
                readback = None
            if not keep:
                continue
        out.append(line)
    if any(staged.values()) or packed or readback:
        raise ValueError(f"incomplete matrix staging in activation tile {p}")
    return "\n".join(out) + "\n"
