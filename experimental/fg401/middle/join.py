"""Generate native FG 4.0.1 passes that join the residual stages at two scales."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from front import join as front
from native176 import structured


# SHA-256 of IR (without trailing NUL), state machine, direct loops.
PINS = {
    108: ("d5fba939d17758399b0b5c3353e6666a1e694f36da5b6aa25b16d9518f170fb6",
          "c048d7edf8f095c6b8daa8144ea064d51ebacbcb763517f97c1d0e5d19cf39e6",
          "48669dfbc5be9abc7e01eb7e022e9b1f6f796ee9ed0512d374da475a7419dcd0"),
    110: ("59a27de84f9c386d5abae5143d98c93f54591217bf7e3b5a08f9e368d6b73d14",
          "cde4499c0acf1cb8b2045352499d77663fac862774cf1044eed60304d6edb698",
          "084e1b8572a93cfbca98b784c7067d00648e41e5835b0e5cf4ecf4cb71a7c2e7"),
    115: ("60ab859e7044e443dd1db43e5b1851cb7a5357427c4dc4a38bb7cba36732251d",
          "9fcbda0edbd8827925690d4d62a84abb1b82f389aeeb00fdeedf523e2852f238",
          "2566e3397f3247e8d963cde0ac8b951f43d098d734de4aa5afd00770967c3899"),
    117: ("9172ac52790f427da83da7d800faa1e05dc689a939656758327082194ac0ee13",
          "2f22390be8b1abef49a0e73dc52899a5a3a7fbd9dc546e4fbd0262bf3edaf064",
          "9badd3b8a4590f56e436f398c7c858b49a41c67114d3efdf00e07d6c54be041b"),
    119: ("86b27d58c1718fce241fdb06e0a8d3890926e2effbb27fbc00d12f3476ee993a",
          "4985f4dff20d565498724850a01fb663237f6b1d1c013df4b9e1127926b9a7aa",
          "ae0864e44a3c6082f5c9f07cd28a3ef8e149cb4e86350690daa08d4c9822d2db"),
    145: ("a1566164fd2fad81ae292af5ee87885a055bc9eb2e2746b072879ea359de82de",
          "154d770462cf5852ded6c4cc0c9fddcabbd9dfee6f6d3f95479552540145199a",
          "d9b627328274e6b6bace9b0953aa13d8487acdd9d5ff64451fd0cdaa29ba6e96"),
    147: ("74b6ab8ee7b3b37fb65718ca84167a0acecca2e97fd754efceb48f15b6e4eaf3",
          "fa09433d412559d2362ba9011910d09e0c4001b11f23ece57525224b4f3533a9",
          "ab2021cb4ba2912e6be239f1a3b196185ae77541584cd3c2279d734788442972"),
}


def convert(index, source):
    if index == 119:
        # Same control flow and per-lane layout, with different tensor offsets.
        return front.convert(86, source)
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

    def mask(check, entry, head, body, exit_block, after):
        outside = visit(check, entry, after)
        emit(f"if ({outside}) {{")
        visit(entry, head)
        begin_loop(head, body, exit_block)
        visit(body, head)
        emit("}")
        visit(exit_block, after)
        emit("}")

    if index in (108, 145):
        # Four 2x2 subpixel outputs. Each has a separate activation and
        # edge mask. The last scale also masks unused channels.
        if index == 108:
            first, step = 1970, 113
            checks = (2422, 2490, 2554, 2617)
            stores = (2434, 2500, 2563, 2626)
        else:
            first, step = 1092, 154
            checks = (1708, 1791, 1866, 1940)
            stores = (1735, 1812, 1886, 1960)
        end = first - 1
        skip = visit(0, end, 14)
        emit(f"if (!{skip}) {{")
        visit(14, first)
        for n, (check, store) in enumerate(zip(checks, stores, strict=True)):
            head = first + n * step
            activate(head, head + 13, head + 35, head + 27, head + 42, check)
            after = store if index == 108 else (1720, 1801, 1875, 1949)[n]
            mask(check, after - 2, head + 72, head + 85, after - 1, after)
            if index == 145:
                mask(after, store - 2, head + 113, head + 126, store - 1, store)
            visit(store, head + step if n < 3 else end)
        emit("}")
        visit(end)
    elif index in (110, 147):
        # A full wave transposes each output into a single LDS tile. Only
        # lanes 0..15 read those rows and pack two uint4 stores per pixel.
        delta = 0 if index == 110 else 292
        end = 1101 - delta
        skip = visit(0, end, 14)
        emit(f"if (!{skip}) {{")
        check = 14
        for n, (entry, store, read, after) in enumerate((
            (1100, 1267, 1291, 1425), (1433, 1435, 1459, 1593),
            (1600, 1602, 1625, 1759), (1766, 1768, 1791, 1101)
        )):
            head = 1102 + n * 41 - delta
            store, read, after = store - delta, read - delta, after - delta
            mask(check, entry - delta, head, head + 13, store - 1, store)
            upper = visit(store, after, read)
            emit(f"if (!{upper}) {{")
            visit(read, after)
            emit("}")
            if n < 3:
                # Reconverge before the next 32-lane store overwrites LDS.
                emit("simdgroup_barrier(mem_flags::mem_threadgroup);")
            check = after
        emit("}")
        visit(end)
    elif index in (115, 117):
        outer = 3394 if index == 115 else 7315
        inner, head = outer + 5, outer + 7
        check, second, store = outer + 152, outer + 263, outer + 368
        visit(0, outer)
        emit("do {")
        visit(outer, inner)
        emit("do {")
        visit(inner, head)
        activate(head, outer + 12, outer + 97, outer + 105, outer + 114, check)
        mask(check, check + 12, check + 13, check + 18, second - 1, second)
        mask(second, second + 6, second + 7, second + 12, store - 1, store)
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
    for index in (108, 110, 115, 117, 119, 145, 147):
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
