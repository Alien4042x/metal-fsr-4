"""Generate pinned Metal baselines and direct loops for FG 4.0.1 passes 168–176."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from native176 import structured
from native176.metal import TailGenerator

# Disassembled IR (without trailing NUL), original Metal, direct loops.
PINS = {
    168: ("85505f641647f0d417014c9ac0516b8c71eb30aac65dfaf68ca3f78f9fda19e2",
          "76e3bc537c66d035aaf4335ae89ca3eb60c4852e7a2f90ef308297926d97cc49",
          "6aef5f4af66edcf0371e0c88399157d19b1c41ddaae479a3db8b0b27945ae8be"),
    170: ("bfd329a6d9d0bdace7cc402723d93f2b5388e48de111c0c058ae7b1a25ec7932",
          "dd80e7b5c5e9c506c7c2e692d21639599d3014fab8e292e7b83031f5b6cd019e",
          "747f906be601dac2a0b1a7ed6f88beef94abba24744e587471d0d998cee328d1"),
    172: ("84f8b866ca1d2fe362076b339fde040404008f38c3f73204cb976043d8d87ec7",
          "c19a09066a5c20de1c91051c8b6ccd0ec577f2dc4602eef924e672c301fed072",
          "385fd0d7e7b13f9f51d6fbcfbe41be1cd701ba60fcb2e54f3a6ebceeb0165b27"),
    174: ("da0b7d8ac530057602281a86fa1c0674f61c90f8fcbf328e1f0fe7115d916ba2",
          "6b508226fe7fa16e784a2e541376ac4c1120eab00cf337860b7bb00c7e5a2c06",
          "9889b30c997b184389dec1593c2cf5b95cdaab68227a1dc82e9c9fd0edc79477"),
    176: ("8ba3aa2ec811706633f2bfb23bec6d349ea3710afaf2cf587c27fdf7dc989baf",
          "15047ec35a29ad7477ad0bb2a2df30dd01cc11aa62d94c43c4492072df66e4f3",
          "20e527c41d3bc9d8805e502c245f2a9bf336fcbed2f3d6984be3cded74d6632b"),
}


def convert(source):
    """The first four passes share this CFG. Keep every phi's incoming edge."""
    prefix, blocks = structured.split_blocks(source)
    if len(blocks) != 30:
        raise ValueError(f"expected 30 blocks, got {len(blocks)}")
    lines = [prefix.rstrip("\n"), "    uint predecessor = 0xffffffffu;"]

    def emit(text):
        lines.append("    " + text)

    def visit(index, *targets):
        if index not in blocks or blocks[index][2] != targets:
            raise ValueError(f"unexpected edge or missing block {index}")
        body, predicate, _ = blocks.pop(index)
        emit(f"{{ // block {index}")
        if body:
            lines.append(body)
        emit(f"    predecessor = {index}u;" if targets else "    return;")
        emit("}")
        return predicate

    def head_loop(head, body, after):
        emit("while (true) {")
        cond = visit(head, body, after)
        emit(f"if (!{cond}) break;")
        visit(body, head)
        emit("}")

    def repeat_until(index, after, head):
        cond = visit(index, after, head)
        emit(f"}} while (!{cond});")

    visit(0, 16)
    for outer, inner, latch, after, end in ((16, 21, 18, 101, 107), (107, 112, 109, 192, 3802)):
        emit("do {")
        visit(outer, inner)
        emit("do {")
        cond = visit(inner, inner, latch)
        emit(f"}} while ({cond});")
        cond = visit(latch, outer, after)
        emit(f"}} while ({cond});")
        visit(after, end)

    emit("do {")
    repeat_until(3802, 3801, 3802)
    visit(3801, 6581)
    emit("do {")
    repeat_until(6581, 3904, 6581)
    visit(3904, 6669)

    emit("do {")
    visit(6669, 6671)
    head_loop(6671, 6709, 6748)
    repeat_until(6748, 6668, 6669)
    visit(6668, 9246)
    emit("do {")
    repeat_until(9246, 6804, 9246)
    visit(6804, 9334)

    emit("do {")
    visit(9334, 9402)
    head_loop(9402, 9407, 9507)
    cond = visit(9507, 9516, 9591)
    emit(f"if ({cond}) {{")
    visit(9516, 9517)
    head_loop(9517, 9522, 9590)
    visit(9590, 9591)
    emit("}")
    repeat_until(9591, 9333, 9334)
    visit(9333)
    if blocks:
        raise ValueError(f"unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {entry["id"]: entry for entry in shaders}
    outputs = {}
    for index, (ir_sha, base_sha, loops_sha) in PINS.items():
        path = work / f"fg-shader-{index}.bin"
        dxil = path.read_bytes()
        record = manifest[index]
        if len(dxil) != record["bytes"] or sha256(dxil).hexdigest() != record["sha256"]:
            raise ValueError(f"wrong pass {index} DXIL")
        ir = path.with_suffix(".bin.ll").read_text().rstrip("\0")
        if sha256(ir.encode()).hexdigest() != ir_sha:
            raise ValueError(f"wrong pass {index} IR")
        base = TailGenerator(ir, index).generate()
        if sha256(base.encode()).hexdigest() != base_sha:
            raise ValueError(f"wrong pass {index} baseline")
        loops = structured.convert(base) if index == 176 else convert(base)
        if sha256(loops.encode()).hexdigest() != loops_sha:
            raise ValueError(f"wrong pass {index} loops")
        outputs[index] = (base, loops)

    for variant in ("base", "loops"):
        (dest / variant).mkdir(parents=True, exist_ok=True)
    for index, (base, loops) in outputs.items():
        (dest / "base" / f"{index}.metal").write_text(base)
        (dest / "loops" / f"{index}.metal").write_text(loops)
