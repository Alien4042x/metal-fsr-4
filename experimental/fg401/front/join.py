"""Generate native FP16 FG 4.0.1 passes 86, 88 and 90 before the residual stack."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from native176 import structured


# SHA-256 of IR (without trailing NUL), state machine, direct loops.
PINS = {
    86: ("b8d312602c84208163d923f6326fd0acd67a34e383a7fdab39c8f5d9908dce13",
         "11e9f3d1186b3be04c25e551b0e714b3fb9dc9a30896df5750baeea642210bcd",
         "08ccbbae226b77a0dff76b612458b5840dfc4f829113ec612dfeeaadb621e49a"),
    88: ("479511fe84200ae6be1538e3a5f286c0a381659b818ad47f50523a53fd73d975",
         "c0f39f5e772bd9dc584e2f98d9b84e50e0bf7224c0c0d7715770b2c65ef7c500",
         "db7ecf5fd277969a39ce1b76cd5b7f42b26c447ecd40efa9f8317338c7b60d1d"),
    90: ("2b4543d8ef2ec57571d6b807e2e5ba213c7154bd9f36414ddb558e3c80df65ac",
         "45d38eee5c8a395a1d4d1de38e7b652c3294e25644308bbe32076a87641ae054",
         "cd5ad6ade720a4fde678cbea671d518afda9f635cea3e50781f32807be09e7fb"),
}


def convert(index, source):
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

    def activate(head, branch, identity, negative, merge, check):
        begin_loop(head, branch, check)
        positive = visit(branch, identity, negative)
        emit(f"if ({positive}) {{")
        visit(identity, merge)
        emit("} else {")
        visit(negative, merge)
        emit("}")
        visit(merge, head)
        emit("}")

    def mask_edges(check, entry, head, body, exit_block, store):
        outside = visit(check, entry, store)
        emit(f"if ({outside}) {{")
        visit(entry, head)
        begin_loop(head, body, exit_block)
        visit(body, head)
        emit("}")
        visit(exit_block, store)
        emit("}")

    # The unrolled convolution in block 0 precedes all per-lane branches.
    # Pass 90 keeps one 16x16 tile in PHIs. The other passes visit three
    # output planes, each with two tiles in a 48-word per-lane array.
    if index == 90:
        visit(0, 1167)
        activate(1167, 1180, 1194, 1201, 1209, 1239)
        mask_edges(1239, 1250, 1251, 1264, 1292, 1293)
        visit(1293)
    elif index in (86, 88):
        outer = 5062 if index == 86 else 16179
        inner, head = outer + 5, outer + 7
        check, store = outer + 152, outer + 262
        visit(0, outer)
        emit("do {")
        visit(outer, inner)
        emit("do {")
        visit(inner, head)
        activate(head, outer + 12, outer + 97, outer + 105, outer + 114, check)
        mask_edges(check, check + 11, check + 12, check + 17, store - 1, store)
        tile_done = visit(store, outer + 2, inner)
        emit(f"}} while (!{tile_done});")
        plane_done = visit(outer + 2, outer - 1, outer)
        emit(f"}} while (!{plane_done});")
        visit(outer - 1)
    else:
        raise ValueError(f"unsupported pass {index}")
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in (86, 88, 90):
        ir_sha, base_sha, loops_sha = PINS[index]
        path = work / f"fg-shader-{index:03d}.bin"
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
