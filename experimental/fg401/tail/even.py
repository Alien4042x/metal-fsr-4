"""Generate direct Metal loops for the 18 even FG 4.0.1 passes from 154 to 188."""
from hashlib import sha256
import json
from pathlib import Path
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from native176 import structured
from native176.metal import TailGenerator
from native_range import even as middle

# SHA-256 of IR (without trailing NUL), TailGenerator baseline and direct loops.
PINS = {
    **middle.PINS,
    154: ("92bcf8e9d6426dbb64f3cd42fee7f77438b9a93ff0dc8b334326cb631fab3136",
          "d8e0f6f0ac8b4c82609ce921693ff0797f7d78ded3a41aa6a5f63553a40435dd",
          "34592508a7c15047ac17f97603757022a68d84a6fe3f215daf5d1a5c82262e0a"),
    156: ("37879bdb42d7975cb8d817821ea94820401922b7683bd970508e51838dc9d82f",
          "2245be3a867338a2bb7474931eb28e02270c861e8ec8246132536150b303c18e",
          "6d9f93220a22b853258c1b07c6426c03092b4773474641a4111997a646941726"),
    158: ("1afe91ed2104f1a1a5ca299b34585c998df535c233cb56b3b9b02af950c0ea00",
          "68c40efa77eb8a05c33b47c8880ebd226d0e332caac95e9a68ad9228aeb97811",
          "d457ecf5a08598f6e92fe0aaed41969213644ea860ac9aa0621a9a5ce01d8c58"),
    160: ("d43e3d28b074352bea2566000a0cb6c4fca7ee99571b067ee261b8854f098ebf",
          "70d865e31fb281d4d8572a315ab2ffdd374d091283dc1406294957f5581cbf2b",
          "c519fbe0ae3a3752e52d93aca7abb57b1637e7a0ff3245452cbcebf8307cd340"),
    162: ("422a617de8d7cefb3297a7179a22aad3ecb90ba94673b3dd7b2458fdf559bfef",
          "3f3b3cc5b4e7fcd3ea521eaa622126c97505ad66064d5f45b50b34120fcbe855",
          "b981eb6687e04c8ca65555334c9cb4a8999542310c3abbdea12d7122aa06ab98"),
    164: ("47f5ff6ea2d7cbf0222ccc9a43e7a2f09980c856d737ce0993f9f565e328b9cb",
          "8cda103d93c18ea4e387ae403a1479d21c62574af8a9cd5cb8f7a45e951c66ee",
          "3ba663142e37a6845ec6f8c2556064bfc2cf6b5210f6adc9716990fe5b224639"),
    166: ("a4f8f2187bb4742d0ea77c92537092c07eb8510731aa15bbbd1768d81bb25aa0",
          "e43963c298dcadbb417ada4d442d7b72d4a8a879819628ece8a7d0453aa3f9fa",
          "ecdfdf067b96066342c5093aa9b46d020e6ea33107ca7ce0593d763166791105"),
    178: ("47640fa6e13a28abb815d6ff4096f62b1d4983574684d819db07317c60487d28",
          "b4a2944a99f3936962fd4f768a070abb73ddfa809ec79454cdca4e7cf71588a7",
          "8ee254e09153d55ea71177ab1613e65404a66a53d12de6c9d3f639ea52303de1"),
    180: ("cbb5f4491fe609c9be52bd1b6f5cf9fa66f7c656e7c3263b7fc3e83ae1c65d9d",
          "53bd680860bd68d6253d3e9d66b15b7a152689aafb59aaa25c915883d8fc1989",
          "6ace94d67c42f88dafa3892e1be56e13868fb273caa4e42020e5a14a4cb3c7f3"),
    182: ("3ba39e1145f520699e4e67839624cb6e60c38c1cd7109bcb4d7c479622d8f4e2",
          "f87d26eb63b26aee2013ce817c2e4ec96fc4140527d2d2b4ec0f2b891c69800b",
          "6ca7eba41df62d7b93ae26d41d865599cbdf67945ceb038d84c987d975cb0a2f"),
    184: ("34d9d12f9c20995a687d248aaa2318ff8c40c9b487d41bf4fb261e37dc6853fd",
          "e277eaa68a5c192f2fa658154c1d91de114f2796c85939caaf33249608e672b5",
          "bfc07644b145585d1046bfbb21a97c21ae02038d1887ccc2ef2134e4f6237ff0"),
    186: ("905e6452b8b65500e2cd4c1183e2f4224de886dd7c242508d4ac5cf4cf1cb137",
          "dbeaa70b2e4a84eababfa12b44ffc87947b0a17cb5dea27cdf90654da3ba5e9d",
          "ad3a95c40f9694bde5316ad2ebe8e02ee2bee83a340c8cbe0077ce41fa0127c0"),
    188: ("29d770e4bde238e348f0e611168765582816a4c7439a1b01febe084ddf02c509",
          "58891ac09bc9ddefcb01dfc4049e54a17d1f51e3e44d111730b52b59b8b9cbc2",
          "fb3aed540c1adf1fb22c2c4b388d9ded7b444b9882adf9ea637783f7996803eb"),
}


def convert(index, source):
    if index == 176:
        return structured.convert(source)
    if index in middle.PINS:
        return middle.convert(source)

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

    def head_loop(head, body, after):
        emit("while (true) {")
        cond = visit(head, body, after)
        emit(f"if (!{cond}) break;")
        visit(body, head)
        emit("}")

    def conditional_loop(branch, entry, head, body, exit_block, after):
        cond = visit(branch, entry, after)
        emit(f"if ({cond}) {{")
        visit(entry, head)
        head_loop(head, body, exit_block)
        visit(exit_block, after)
        emit("}")

    def repeat_until(latch, after, head):
        cond = visit(latch, after, head)
        emit(f"}} while (!{cond});")

    if index == 154:
        visit(0, 7282)
        emit("do {")
        visit(7282, 7287)
        emit("do {")
        visit(7287, 7289)
        head_loop(7289, 7294, 7407)
        conditional_loop(7407, 7418, 7419, 7424, 7516, 7517)
        repeat_until(7517, 7284, 7287)
        repeat_until(7284, 7281, 7282)
        visit(7281)

    elif index in (156, 166):
        outer = 5054 if index == 156 else 9828
        visit(0, outer)
        emit("do {")
        visit(outer, outer + 5)
        emit("do {")
        conditional_loop(outer + 5, outer + 17, outer + 18, outer + 23, outer + 115, outer + 116)
        repeat_until(outer + 116, outer + 2, outer + 5)
        repeat_until(outer + 2, outer - 1, outer)
        visit(outer - 1)

    elif index in (158, 160, 162, 164, 178, 180, 182, 184):
        # The two layouts differ in the length of the unrolled arithmetic.
        if index in (158, 162, 180, 184):
            start, after, head = 2687, 1084, 4258
        else:
            start, after, head = 2696, 1093, 4268
        visit(0, 15)
        for outer, inner, latch, end, target in ((15, 20, 17, 100, 106), (106, 111, 108, 191, start)):
            emit("do {")
            visit(outer, inner)
            emit("do {")
            cond = visit(inner, inner, latch)
            emit(f"}} while ({cond});")
            cond = visit(latch, outer, end)
            emit(f"}} while ({cond});")
            visit(end, target)

        emit("do {")
        repeat_until(start, after, start)
        visit(after, head)
        emit("do {")
        visit(head, head + 2)
        head_loop(head + 2, head + 40, head + 79)
        exit_block = head - 1485
        repeat_until(head + 79, exit_block, head)
        tail = head + 136
        visit(exit_block, tail)
        emit("do {")
        visit(tail, tail + 68)
        head_loop(tail + 68, tail + 73, tail + 173)
        conditional_loop(tail + 173, tail + 182, tail + 183, tail + 188, tail + 256, tail + 257)
        repeat_until(tail + 257, tail - 1, tail)
        visit(tail - 1)

    elif index == 186:
        cond = visit(0, 1100, 12)
        emit(f"if (!{cond}) {{")
        conditional_loop(12, 1099, 1101, 1114, 1265, 1266)
        conditional_loop(1266, 1329, 1142, 1155, 1330, 1331)
        conditional_loop(1331, 1391, 1183, 1196, 1392, 1393)
        conditional_loop(1393, 1453, 1224, 1237, 1454, 1455)
        visit(1455, 1100)
        emit("}")
        visit(1100)

    elif index == 188:
        visit(0, 3687)
        emit("do {")
        conditional_loop(3687, 3699, 3700, 3705, 3797, 3798)
        cond = visit(3798, 3973, 3878)
        emit(f"if (!{cond}) {{")
        visit(3878, 3973)
        emit("}")
        repeat_until(3973, 3686, 3687)
        visit(3686)
    else:
        raise ValueError(f"unsupported pass {index}")

    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in range(154, 189, 2):
        ir_sha, base_sha, loops_sha = PINS[index]
        path = work / f"fg-shader-{index}.bin"
        dxil = path.read_bytes()
        row = manifest[index]
        if len(dxil) != row["bytes"] or sha256(dxil).hexdigest() != row["sha256"]:
            raise ValueError(f"wrong pass {index} DXIL")
        ir = path.with_suffix(".bin.ll").read_text().rstrip("\0")
        if sha256(ir.encode()).hexdigest() != ir_sha:
            raise ValueError(f"wrong pass {index} IR")
        base = TailGenerator(ir, index).generate()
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
