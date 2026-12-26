"""Generate native FG 4.0.1 Metal loops for the matrix passes from 24 to 52."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from front.body import TwoWaveGenerator
from native176 import structured


FOUR_WAVE = range(26, 48, 3)
# SHA-256 of IR (without trailing NUL), state machine, direct Metal loops.
PINS = {
    24: ("7c60093a1b404d6a2f55f5813a1257d5408e2c07f4fe1f41ec987c695dd174f1",
         "54756ad82642b4f6daa2efaeb801de493a64b89fbe77fdde82c3c80e94a7fd15",
         "886d4f8e3358e182b71072eef1de58286d287f7d99e2a3e5f85ccd3f301c5c81"),
    26: ("2022799dfdd37c05b6bb95c21a9cb2302a1fd2ec8b1763eeb25e39fa3babf699",
         "c33d3c54b75397d8010ce18eb9bb0e00d4ca3a38c80ef5f2617eb8938f045446",
         "efbe9f9a426b4eba6dc9d630fd8ded77dddf5baa690d463b781986140f85cd4a"),
    29: ("f172fda27bcf262c5e054ec774ff73205e7f43384278c56ebfe66eddb7e23244",
         "a79de0008c2d9c2cbfb9b9e43f851a77545c3455646f99de61e297f2070ec8a9",
         "6d1042627562ab414edeea7f88b05afb0974239a679af58c1b5006a9ee3cd0a1"),
    32: ("eb70a3609d8465e504d2783a70703fef407cf6f74cd7baff464d860483a96a0e",
         "c737c57074860598f6b241e9d6e481c10c571fa92b93209cdbc8544157dd988b",
         "a82de37b1e777976e4e240ce121c0df770abedef9c9f47e0750b89c40229cc08"),
    35: ("83baac75cade77a238ede197b14f81c534a6514fa8d624645e6736a33c76a0a7",
         "d8e2b18ba8dd7e50381d67b9cfe88dbe875999660b71fe8357474ecf0dbe6649",
         "fea43b5eb6474e25d52e84cb6a45d73e1eacfc0d5d9fc091e725735d5f9b563b"),
    38: ("d17f2bf7af04fd2089c8e69b1b0efb4a43b719c04f3fd9696724bd5abc306fa3",
         "0e23489075ac64eaa5531b8587e25e991d1ff9d622670e7d6f8fadc2b0858e5e",
         "b76abdb49f479004edb52a2936db1698898fd14fdcd1fee83967e65ad891ad50"),
    41: ("b373ba292c2ad5f51c26363e4a646e3c52693375599f5d33c3832908194f9ddf",
         "bf55b9c55a7670c1d9749b85817e01a3d2a0ed972a3ec94a5243cf3590b52c73",
         "17ac9f4b216138a5b45b73565f7ffc1e432352b5a47fcbe8f4226cfe55c94aea"),
    44: ("23517000989b70e7c720eb2a1fa6f455d8e722850de327cd7631899703baae16",
         "1707d15836bb1722630e7fc6c729f02bd8954bc878ab6f99f3195870b63c174d",
         "00250458d99031b15988d2a3aa3450ff9d94fd25e66ee4f923b8ecd68c9b731e"),
    47: ("65ddd48f09a06b0a3329b9cdfd4c6a88cf41faae401b961b1174afecd814cdcc",
         "79361f2c2dc12a7485766e12f64e4fe0191f76700c29b1318f8da6e0d761b07c",
         "2e65c8004058c564de7cb633dc5b8a25a03cfa321f8e79bf7a3d2be7202ae42c"),
    50: ("336d401782fa00f3919ec5bc2945f6c95610d81f76d3fb8ca623ed48db1eeb0b",
         "2666d6b6c0e2871ee59a8fd34c451c3d991985cfe91f68e19131f17fd23ea613",
         "ef8385dc019358fad75446fd2bdde719b5614b27951328e15688706bb9474f4c"),
    52: ("207361cc21fa8c45c88bec98896f41af31f3fbf4199b113ae3444e18df98126a",
         "9da48d17e6561580fc4fb81c4aca21f0e3dc6e00bc8d57c190353cf1dc7f2d67",
         "e7b1a03219f3a279a5a053969b12f076fe0722ce83d6df7ced35b4bb14bb8e10"),
}


class FourWaveGenerator(TwoWaveGenerator):
    """Four independent 16x16 matrix tiles feed one shared F32 reduction."""

    def emit(self, line=""):
        tile = re.fullmatch(r"    threadgroup (half|float) (mmaA|mmaB|mmaC|mmaResult)\[256\];", line)
        if tile:
            super().emit(f"    threadgroup {tile[1]} {tile[2]}Storage[1024];")
            return super().emit(f"    threadgroup {tile[1]} *{tile[2]} = {tile[2]}Storage + 256u * waveZ;")
        super().emit(line)


class TransposeGenerator(ResidualGenerator):
    def emit_lds_store(self, group):
        # Only lanes 0..15 read each transposed tile. Finish those reads
        # before any lane starts writing the next tile to the same storage.
        if self.current_block in (2314, 2481, 2647):
            self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")
        return super().emit_lds_store(group)


def baseline(index, ir):
    generator = FourWaveGenerator if index in FOUR_WAVE else ResidualGenerator
    if index == 52:
        generator = TransposeGenerator
    return generator(ir, index).generate()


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

    def head_loop(head, body, after, branch=None):
        emit("while (true) {")
        cond = visit(head, body, after)
        emit(f"if (!{cond}) break;")
        if branch:
            yes, no, join = branch
            pred = visit(body, yes, no)
            emit(f"if ({pred}) {{")
            visit(yes, join)
            emit("} else {")
            visit(no, join)
            emit("}")
            visit(join, head)
        else:
            visit(body, head)
        emit("}")

    def conditional_loop(branch, entry, head, exit_block, after):
        cond = visit(branch, entry, after)
        emit(f"if ({cond}) {{")
        visit(entry, head)
        head_loop(head, head + 13, exit_block)
        visit(exit_block, after)
        emit("}")

    if index == 24:
        visit(0, 2271)
        head_loop(2271, 2284, 2343, (2298, 2305, 2313))
        conditional_loop(2343, 2354, 2355, 2396, 2397)
        visit(2397)
    elif index in FOUR_WAVE:
        visit(0, 29)
        emit("do {")
        more = visit(29, 29, 895)
        emit(f"}} while ({more});")
        # Every wave publishes its tile and reaches the threadgroup barrier
        # in 895. Wave zero then reduces all four tiles and adds the residual.
        first_wave = visit(895, 965, 1538)
        emit(f"if ({first_wave}) {{")
        visit(965, 1296)
        head_loop(1296, 1310, 1309)
        visit(1309, 1362)
        head_loop(1362, 1375, 1434, (1389, 1396, 1404))
        conditional_loop(1434, 1443, 1444, 1485, 1486)
        visit(1486, 1538)
        emit("}")
        visit(1538)
    elif index == 50:
        skip = visit(0, 3727, 14)
        emit(f"if (!{skip}) {{")
        visit(14, 3728)
        for head, after, join, target in ((3728, 4180, 4192, 3841), (3841, 4248, 4258, 3954),
                                          (3954, 4312, 4321, 4067), (4067, 4375, 4384, 3727)):
            head_loop(head, head + 13, after, (head + 35, head + 27, head + 42))
            conditional_loop(after, join - 2, head + 72, join - 1, join)
            visit(join, target)
        emit("}")
        visit(3727)
    elif index == 52:
        skip = visit(0, 1980, 14)
        emit(f"if (!{skip}) {{")
        for branch, entry, head, after, body, join in ((14, 1979, 1981, 2146, 2170, 2304),
                                                       (2304, 2312, 2022, 2314, 2338, 2472),
                                                       (2472, 2479, 2063, 2481, 2504, 2638),
                                                       (2638, 2645, 2104, 2647, 2670, 1980)):
            conditional_loop(branch, entry, head, after - 1, after)
            skip = visit(after, join, body)
            emit(f"if (!{skip}) {{")
            visit(body, join)
            emit("}")
        emit("}")
        visit(1980)
    else:
        raise ValueError(f"unsupported pass {index}")
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in (24, *FOUR_WAVE, 50, 52):
        ir_sha, base_sha, loops_sha = PINS[index]
        path = work / f"fg-shader-{index:03d}.bin"
        dxil = path.read_bytes()
        row = manifest[index]
        if len(dxil) != row["bytes"] or sha256(dxil).hexdigest() != row["sha256"]:
            raise ValueError(f"wrong pass {index} DXIL")
        ir = path.with_suffix(".bin.ll").read_text().rstrip("\0")
        if sha256(ir.encode()).hexdigest() != ir_sha:
            raise ValueError(f"wrong pass {index} IR")
        base = baseline(index, ir)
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
