"""Generate native Metal for the FP16 FG 4.0.1 input convolutions, PSOs 2..22."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from native176 import structured


# SHA-256 of IR (without trailing NUL), generated state machine, direct Metal loops.
PINS = {
    2: ("db5585e4ad97953d5dd2505a6569f1fee7706290843c4f6c619c0aefbed2e77c",
        "c8142d5b9008b507bf62fc898736d8060090c40696fdc565c35e8cb33bf2db85",
        "ba82cd9f530d19a3b58679ffc2925c67d5d621453da51cc2eed2aeff21cbf7a2"),
    4: ("4c6de6a181d8c94611adb4676060fd8e6bc0b719de5c9da6e8eb7177d544c0be",
        "7726b16226ff5783d0c70b856e138d228a3d363457112d50b522d4eb8483ef2c",
        "cdb64a4a25de8c0be6ba394c573734771217e9df07474aaa4002af1eddb31f9e"),
    6: ("dc0a6f246961012dd2e478613dcaed9943f5b833efc3e956a15be55efc6197cb",
        "9c76488b196cce490c48d66eae81ece1286ecbd6489d56ff78df6d27a2f30130",
        "99516e2585adfcd39b338797e4671d7a7a267369d0f441157a1b1f2a867b6578"),
    8: ("f0c762e58680d9ed5465eba9a304565ac4a337e37cd15cc56afeca3ff5d7200b",
        "d13b5c6a2d964d68aae31f2835f6d452b7765fe59d00a3c5f48df04eaeceb7f7",
        "9ff5786b94a315ed7a44283e1b336518cea6ad4c96672b1597c71a42485c404a"),
    10: ("3f32ec9f804e052efd6288db9a6b5d7e6ee4855ef07d231dfbac00ae9039234b",
         "358272d0eca9422cb9bbd2ebf54dcba9093a7aab602b96fc61960c1a5dda3b04",
         "95b029e8862f7512e578ad95c8413219739eda427bb9fc4895fe5384e813d3d6"),
    12: ("52ff62686d58773675730d58e09d3fdaa4ca3cb4b5d3467809f1ae62f1043ca0",
         "db516d4789e95a5b7cc26a2cc0e35f2a9bc56f6877416627844339851bc800d0",
         "a3a2341174d1853b8cc65955a0989a84a8cb2690a5adbd055ba623cef3523338"),
    14: ("006e0868144f8e7e0ebd40e453d88199cb7154c4a853bb46a179a52394fcc323",
         "f5a39dde0478b3ce81c01ea66e05565a14c1464cfc1bca88e697ff17c6cfd278",
         "c6b5be0b9e5195f4f7c82de789f896c99dd17acb9c2e97249f1afec4c22ca726"),
    16: ("eec97f4e682b1519dee7ff612fa1d1814f936e4f0045a951fee8759aa7b00a11",
         "907b9c3a1e8e870c4d9c8b4f7d7e0da4743679a04b022d9c175caca74b6a6ccd",
         "4d1909cd83b2ebd5bdc518ab14c6c564700392ac6355d8091d54ed0b18b271a2"),
    20: ("4d16fd129bcbca6f1484e89fa9f8f048a7533bf71dfa21b3e46ab0b6a1d3f0d7",
         "47350a018b3378f07342790af1117e0e7767f91f9b8b32d8592d04fc63eebb22",
         "c2045b7bcd217c3d4d3eddb9d00181152244c3ca2cedd495b9d0d3151806fa5b"),
    22: ("8595e4ad6ae104bc87424d85b624b9793a7bf35c27dfcffb590f08b3eb1cf1ff",
         "ff36447068e71f6989ccae8f0104de8e7e85885b3105cee091db8f004440b788",
         "463ff6afa47a343cbfdf323881332707e8611ff75ffe959592c359fa1c0d24f1"),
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

    def mask(check, entry, head, body, exit_block, after):
        outside = visit(check, entry, after)
        emit(f"if ({outside}) {{")
        visit(entry, head)
        begin_loop(head, body, exit_block)
        visit(body, head)
        emit("}")
        visit(exit_block, after)
        emit("}")

    if index in (2, 4, 6, 10, 12, 14):
        # Two output planes, each with two adjacent 16x16 tiles per wave.
        outer = {2: 1812, 10: 1828}.get(index, 7297)
        inner, head = outer + 5, outer + 7
        check, store = outer + 152, outer + 262
        visit(0, outer)
        emit("do {")
        visit(outer, inner)
        emit("do {")
        visit(inner, head)
        activate(head, outer + 12, outer + 97, outer + 105, outer + 114, check)
        mask(check, check + 11, check + 12, check + 17, store - 1, store)
        tile_done = visit(store, outer + 2, inner)
        emit(f"}} while (!{tile_done});")
        plane_done = visit(outer + 2, outer - 1, outer)
        emit(f"}} while (!{plane_done});")
        visit(outer - 1)
    elif index in (8, 16):
        # A uniform bounds check precedes the four subpixel outputs. Each
        # transpose uses 32 writers and 16 readers packing six half channels.
        skip = visit(0, 808, 14)
        emit(f"if (!{skip}) {{")
        check = 14
        for n, (entry, store, read, after) in enumerate((
            (807, 974, 998, 1062), (1070, 1072, 1096, 1160),
            (1167, 1169, 1192, 1256), (1263, 1265, 1288, 808)
        )):
            head = 809 + n * 41
            mask(check, entry, head, head + 13, store - 1, store)
            upper = visit(store, after, read)
            emit(f"if (!{upper}) {{")
            visit(read, after)
            emit("}")
            if n < 3:
                # Finish the lower lanes' reads before any lane reuses LDS.
                emit("simdgroup_barrier(mem_flags::mem_threadgroup);")
            check = after
        emit("}")
        visit(808)
    elif index in (20, 22):
        # The grid's z coordinate selects the plane. One tile fits in PHIs.
        head = 804 if index == 20 else 5025
        check, store = head + 72, head + 126
        visit(0, head)
        activate(head, head + 13, head + 27, head + 34, head + 42, check)
        mask(check, check + 11, check + 12, check + 25, store - 1, store)
        visit(store)
    else:
        raise ValueError(f"unsupported pass {index}")
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index, (ir_sha, base_sha, loops_sha) in PINS.items():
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
