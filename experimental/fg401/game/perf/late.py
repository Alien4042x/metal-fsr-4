"""Specialize the final five-channel softmax of the pinned fast FG 4.0.1 graph."""
import argparse
from hashlib import sha256
from pathlib import Path
import re


SOURCE = Path(__file__).resolve().parents[4] / ".local/fg401/tail/fast/188.metal"
PIN = "4920392ee1936c9daf081f93e8872748cab10dd28bb2a0392151e5f4b6a70594"


def convert(src):
    if sha256(src.encode()).hexdigest() != PIN:
        raise ValueError("unexpected fast pass 188 source")

    # Only channels 0..4 reach the final softmax. Retain the original upper
    # 8x8 MMA chains and their loads, in order, for each of the four x tiles.
    prefix, block = src.split("    { // block 0\n")
    matrix, output = block.split("        predecessor = 0u;\n")
    lines = [line for line in matrix.splitlines()
             if not re.search(r"acc[08]_8[08]|simdgroup_store|simdgroup_barrier|mmaResult|local_10", line)]
    live = {name for line in lines if "simdgroup_multiply_accumulate(" in line
            for name in re.findall(r"frag\d+", line)}
    lines = [line for line in lines if not (
        (m := re.search(r"(?:simdgroup_half8x8 |simdgroup_load\()(frag\d+)", line))
        and m[1] not in live)]

    # Instead of two 16-pixel transposes through local_10 and ldsStore,
    # store one 8x32 row-major slab. Lane L now owns column L. Zero the
    # masked logits before softmax, including the padding at the right edge.
    for column in range(0, 32, 8):
        acc = f"acc{column // 16 * 8}_0{column % 16}"
        lines.append(f"        simdgroup_store({acc}, mmaResult + {column}, 32);")
    lines.extend([
        "        simdgroup_barrier(mem_flags::mem_threadgroup);",
        "        v3879 = v11 + waveLane;",
        "        const bool valid = v3879 < constants[90u][0] && v7 < constants[90u][1];",
    ])
    for channel in range(5):
        lines.append(f"        v{3884 + 5 * channel} = half(valid ? "
                     f"mmaResult[{channel} * 32 + waveLane] : 0.0f);")

    # Preserve the exact sequence of FP16 max/sub, FP32 exp/sum/div,
    # conversion, clipping, address calculation and three packed stores.
    lines.append(output[output.index("        v3905 ="):output.index("        predecessor = 3878u;")].rstrip())
    body = "\n".join(lines)
    used = set(re.findall(r"\b\w+\b", body))
    signature, declarations = prefix.split("    threadgroup float mmaResult[256];\n")
    head = [signature + "    threadgroup float mmaResult[256];"]
    for line in declarations.splitlines():
        decl = re.match(r"    (?:threadgroup )?\w+ (\w+)", line)
        if not decl or decl[1] in used:
            head.append(line)
    return "\n".join(head) + "\n    { // block 0\n" + body + "\n    }\n}\n"


def generate(folder):
    if folder.resolve()==SOURCE.parent.resolve():
        raise ValueError("use a separate output directory")
    shader = convert(SOURCE.read_text())
    folder.mkdir(parents=True, exist_ok=True)
    (folder / SOURCE.name).write_text(shader)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
