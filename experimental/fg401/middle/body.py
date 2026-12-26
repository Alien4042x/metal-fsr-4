"""Generate the eight FP16 FG 4.0.1 residual kernels at PSOs 121, 124, …, 142."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from native176 import structured


# SHA-256 of IR (without trailing NUL), state machine, direct Metal loops.
PINS = {
    121: ("b16577a370cbb939395c7447202a9c5b69fd6706af2dad70bccd80f147a02cca",
          "e40e10082f73bd41e39ab961a36868a5a469bea103d3fbcded9ad593fe8aaf3d",
          "db241df854f5edebea8e763847c4531364854e633eeae1239f31c3bd4a4b8b7f"),
    124: ("d734977137402bbfd0ef9854559c4073fffaa60766d605db2dd576c79f97f3c0",
          "0e747ff3e5c0dce08864855b0fec9eb44d59b305918a6b4e817e7b7833c0e088",
          "23b4ec00da00f10543377db888cf1f036b9884a0a95b72772744049164f4b01d"),
    127: ("736e905226107de976dd71ec344ce59287c1c69f3895d2d98f0db26362a40d9d",
          "1f13d2f92990661d4c9133d3fec7476d99ec753e7630dd1e0a337d8d6088f8dc",
          "11b8cc39c1563e436a42c35195fc4a90dd804935c3c177e472443fc2fd639eb8"),
    130: ("31417f01d25334d7a208630a309837f504a3dbbd50f37b436c62555a11b3074e",
          "6b3c7ca778faea1c05105945f920cc332ca7f6e55b142abd794b00771537e40c",
          "9e411df7bb7ca3792b62fd6acb34ad89c56f4269f02dbf506c7bf138efc357b5"),
    133: ("332088bf360668d12e0041d34114e35c815113dcac0eb762ddc470408368ce0f",
          "611824eaf60a6e8db3f7dde9e157ffd3a56203a3b184280db7c46b75a362f255",
          "a17c658d9a75c75fe5089a53bf120f0ad5b49d1b7935d5424e6f1bc5ee36cb96"),
    136: ("24d78199a619a8dd24fc16ce52c03291dd68fb83663e717ce7f1d87500b09c00",
          "98ce722edeefe43786c43094f0935678d78d8fb6fe2c0eb6f2762aa87601f48f",
          "0e6efe7387a7f9404469b033d99c4616a533159f2e1ce45c3044b2504d24af83"),
    139: ("9d8d09ca29928ed5e6be37b5e0052af71509b7ba8166b1129902eba0cbdaccb6",
          "a10aed428c95b623c5bf6dbbb063e4382c9af224427324224e84421f368be3e1",
          "35d7fbdf117e563e9b5ea79c6ef524933b6f556c0f185d8a9241c09a99f7d608"),
    142: ("123448b7704a25a7f85230580d21f52bfd8ccf8c8099c912f204f55d7220a35a",
          "59b0504ad8dbc2acfe68d5552c559dd6d950201b79dd926bfa8bbab49727e7b0",
          "6d71eb233aa8923ebc98cead4fa511a0b315017da799192647ef181bc43e734f"),
}


def convert(index, source):
    """All eight kernels have the same edges and two adjacent output tiles."""
    prefix, blocks = structured.split_blocks(source)
    lines = [prefix.rstrip("\n"), "    uint predecessor = 0xffffffffu;"]

    def emit(text):
        lines.append("    " + text)

    def visit(label, *targets):
        if label not in blocks or blocks[label][2] != targets:
            raise ValueError(f"pass {index}: unexpected edge or missing block {label}")
        body, predicate, _ = blocks.pop(label)
        emit(f"{{ // block {label}")
        if body:
            lines.append(body)
        emit(f"    predecessor = {label}u;" if targets else "    return;")
        emit("}")
        return predicate

    def begin_loop(head, body, after):
        emit("while (true) {")
        cond = visit(head, body, after)
        emit(f"if (!{cond}) break;")

    # The complete SIMD group executes all 54 MMA operations in the entry
    # block. Each tile then adds its residual before the per-lane activation.
    visit(0, 5468)
    emit("do {")
    visit(5468, 5526)
    begin_loop(5526, 5532, 5531)
    visit(5532, 5526)
    emit("}")
    visit(5531, 5656)

    begin_loop(5656, 5661, 5801)
    positive = visit(5661, 5746, 5754)
    emit(f"if ({positive}) {{")
    visit(5746, 5763)
    emit("} else {")
    visit(5754, 5763)
    emit("}")
    visit(5763, 5656)
    emit("}")

    outside = visit(5801, 5810, 5909)
    emit(f"if ({outside}) {{")
    visit(5810, 5811)
    begin_loop(5811, 5816, 5908)
    visit(5816, 5811)
    emit("}")
    visit(5908, 5909)
    emit("}")
    done = visit(5909, 5467, 5468)
    emit(f"}} while (!{done});")
    visit(5467)
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in range(121, 143, 3):
        ir_sha, base_sha, loops_sha = PINS[index]
        path = work / f"fg-shader-{index}.bin"
        dxil = path.read_bytes()
        row = manifest[index]
        if len(dxil) != row["bytes"] or sha256(dxil).hexdigest() != row["sha256"]:
            raise ValueError(f"wrong pass {index} DXIL")
        ir = path.with_suffix(".bin.ll").read_text().rstrip("\0")
        if sha256(ir.encode()).hexdigest() != ir_sha:
            raise ValueError(f"wrong pass {index} IR")
        base = ResidualGenerator(ir, index).generate()
        if sha256(base.encode()).hexdigest() != base_sha:
            raise ValueError(f"wrong pass {index} baseline")
        loops = convert(index, base)
        if sha256(loops.encode()).hexdigest() != loops_sha:
            raise ValueError(f"wrong pass {index} loops")
        outputs[index] = loops

    folder = dest / "loops"
    folder.mkdir(exist_ok=True, parents=True)
    for index, loops in outputs.items():
        (folder / f"{index}.metal").write_text(loops)
