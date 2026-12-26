"""Generate native FG 4.0.1 Metal kernels for odd PSOs 57 through 81."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from early.even import ResidualGenerator
from native176 import structured
from native176.metal import name


# IR without trailing NUL, generated state machine, direct Metal loops.
PINS = {
    57: ("cfb04e72945411e1cd45d3df87e8519cfd9d9f55954bc6f09dcc216abb46970c",
         "08559d229fa85429b9b85967c7822a4e86ab511f85f1b8dab7b9d57e4d49ac1f",
         "957d28a29c796672aa05dd3eba43a33197570156c3979af861c4b2713f7dc764"),
    59: ("4d804eacdd5492f190c976094a9e19d61ec414c5437ee87dd09709c37391889f",
         "dca39aaa891e6295b6493d82e884e6a71899bf2c3fdf47ba52dfec62c3a33c0d",
         "adea9afbcb88ff2a26bb529ec14a6633616a6cb525c8559d211ef4a65b3b6436"),
    61: ("774bd5bf2cf90a62b4988a475130230bff975695caa63972358e4fd672c8cc63",
         "27fa0c5695fb4667466311e667102ceee8e705c83f59dafc15ce91dda395d669",
         "2a9d992d45923f523e64efa62fdc852f6765ed1abf4381f4a881fd26cccefb7e"),
    63: ("e63a8610bebc5fa2c366433f0e75f67c6318acd1a7b23777d8614fdcf33b2e82",
         "bd029c3790aa46091534fbe7ee71668881b0bfb82a9a505d06c0ab1d478aa1ba",
         "98d91c35ae0e837f282d43da4d178cd1b5c7be6460f0003c022311000bc6e37f"),
    65: ("2a8581772adcaa23af2f6aad7e1c6e75d459a222dad112c0a581fa4035d1b4f6",
         "da76bc7fb4c874c7821d0c5ed784f0e34fb4f4137e8b38d7c8be5776db0be98a",
         "bc6c53c3f4126c05896a9265e987e0435d0656655017a6aac3a66ff22aff8f9b"),
    67: ("dacca96c20d579255a7847554699060574b7e898132cf9d86adc163fe86db34c",
         "d4d6ea281d8a409972b2f7adf3442a616bf4ae69cc0bf74d235bad42ec97e92c",
         "c399ab43cf4d8cff522abf187a7a49fca042a4873abfa58fe2eb964e7c656c67"),
    69: ("9398c274a12e28ef53c1aed3d2c5aa99a3213754e53ac1b82ea0383e03863931",
         "2d27979db7606a4e713ab45b3bd299cfc51b5a607cfa7d719724beb565ce8fec",
         "32f80eab2d02a69c34dae0af0fe2986749a2d02659443e009a88bb63b2d13e7f"),
    71: ("9d0ff4cffe9aba6d1b10d412e2a7d13c2060ba8e164a7f99ee7a314b26dae6b3",
         "7a6c60ebdf0f2530fa4e67b84adc18be545c692fb0ccd90583d987d64aec6619",
         "bbb79305e1d098307040b4a2ae29ac5a53f3d9d8823add37531ca65decc0c0a0"),
    73: ("57fa5c629991f146b85de7a6044aa0a6079f81d6e96cd2725652089096405c00",
         "809b95f95b16d925aa27ec79e0eed879c700a748033b21aec949eb41bec8fb13",
         "b84d4907328aa26b677b77a9da632ee077761f9d6147512718b46af5ebdf29b4"),
    75: ("36edc744c5a108788b8eee5700d0c65e93f3450271375493d47f3cb24824f3cf",
         "f9f8e20f2a69c8d3be58c302a001d9ecd0f6a3a8497d187f5cdd0f3504fda3ad",
         "d2be88cb3b22a5baf764bde7347e92d8bdc11f697bfc6bae6b78c48c5cd61118"),
    77: ("a3ba7ec62791dc4ad4625d1c152f6064f3a365958f5fe713c7fbebb40429827e",
         "f14fe2f97a9f92180369d532e9a494965f14762e39744b26974e3ca94b9973db",
         "d167ba73409ba857bd1f1f0c17894c0ee5da288cb9816048570fc1d28300ef3f"),
    79: ("c05a273d2f70cafbe46860c123c36a8d1826681c6b84f6c489a10e17f912ec57",
         "08c12a15e47a995d0e7db318e51b1471d752b93f0823d941fd360b4054a21167",
         "2e9c2b70ea2b2d48104d3cc2d882230ce109fd03ee49170944ec368c30654883"),
    81: ("e0319a711301b7b77c1b605443754979854b48856dcb15af4fbe3e8ced371488",
         "d2fc8575f98547d8f49127dcf8d45a0ed2d0c4e568f3d26d028b36429e820c93",
         "edfd70fd019dc47199efbb8080c5f3a1fa511d0279a6ec4b547241cca3ce2442"),
}
DUAL = range(63, 78, 2)


class TwoWaveGenerator(ResidualGenerator):
    """Two 32-lane SIMD groups compute partial sums, then group zero reduces them."""

    def generate(self):
        if self.lds_arrays != {r"\01?tempLDS@@3PAIA": 1024}:
            raise ValueError("unexpected two-wave LDS")
        # This subclass supplies its own shared array and two private sets of
        # staging tiles. Suppress the base class's single-wave LDS declaration.
        arrays, self.lds_arrays = self.lds_arrays, {}
        try:
            return super().generate()
        finally:
            self.lds_arrays = arrays

    def emit(self, line=""):
        if line == "    uint tid [[thread_index_in_threadgroup]]) {":
            super().emit("    uint waveLane [[thread_index_in_simdgroup]],")
            super().emit("    uint waveZ [[simdgroup_index_in_threadgroup]]) {")
            return super().emit("    threadgroup uint ldsStore[1024];")
        if line == "    uint waveLane = tid & 31u;":
            return
        m = re.fullmatch(r"    threadgroup (half|float) (mmaA|mmaB|mmaC|mmaResult)\[256\];", line)
        if m:
            super().emit(f"    threadgroup {m[1]} {m[2]}Storage[512];")
            return super().emit(f"    threadgroup {m[1]} *{m[2]} = {m[2]}Storage + 256u * waveZ;")
        super().emit(line)

    def _emit_scalar(self, no, line):
        raw = line.split(";", 1)[0].strip()
        match = re.fullmatch(r"(%\d+) = call i32 @dx\.op\.threadIdInGroup\.i32\(i32 95, i32 ([02])\)", raw)
        if match:
            return self.assignment(name(match[1]), "waveZ" if match[2] == "2" else "waveLane")
        if raw == "call void @dx.op.barrier(i32 80, i32 9)":
            return self.emit("        threadgroup_barrier(mem_flags::mem_threadgroup);")
        return super()._emit_scalar(no, line)

    def emit_fill(self, group):
        calls = group["calls"]
        if calls[0]["data"] != 38 or calls[0]["arg0"] != "0" or len(calls) != 9:
            raise ValueError("expected F32 zero fill")
        for call in calls[1:]:
            self.assignment(name(call["result"]), "0u")

    @staticmethod
    def lds_address(group, slot):
        if group["type_code"] != 38 or group["stride"] != "16":
            raise ValueError("expected flat 16x16 F32 LDS tile")
        # AGS addresses and strides in LDS are in words, unlike buffer byte offsets.
        return f"ldsStore[{name(group['offset'])} + {slot*32}u + waveLane]"

    def emit_lds_store(self, group):
        values = [name(c[k]) for c in group["calls"][1:-1] for k in ("arg0", "arg1")]
        for slot, value in enumerate(values):
            self.emit(f"        {self.lds_address(group, slot)} = {value};")

    def emit_lds_load(self, group):
        outputs = [c["result"] for c in group["calls"] if c["phase"] == 2]
        for slot, value in enumerate(outputs):
            self.assignment(name(value), self.lds_address(group, slot))


class TransposeGenerator(ResidualGenerator):
    def emit_lds_store(self, group):
        # The previous tile is read by only half of the lanes. Reconverge and
        # finish all reads before any lane reuses the same 256 words.
        if self.current_block in (1728, 1895, 2061):
            self.emit("        simdgroup_barrier(mem_flags::mem_threadgroup);")
        return super().emit_lds_store(group)


def baseline(index, ir):
    generator = TwoWaveGenerator if index in DUAL else ResidualGenerator
    if index == 81:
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

    def conditional_loop(branch, entry, head, body, exit_block, after):
        cond = visit(branch, entry, after)
        emit(f"if ({cond}) {{")
        visit(entry, head)
        head_loop(head, body, exit_block)
        visit(exit_block, after)
        emit("}")

    def until(latch, after, head):
        cond = visit(latch, after, head)
        emit(f"}} while (!{cond});")

    def activation(head):
        head_loop(head, head + 5, head + 145, (head + 90, head + 98, head + 107))
        conditional_loop(head + 145, head + 156, head + 157, head + 162, head + 254, head + 255)

    if index in (57, 59):
        outer = 6732 if index == 57 else 28555
        visit(0, outer)
        emit("do {")
        visit(outer, outer + 5)
        emit("do {")
        visit(outer + 5, outer + 7)
        activation(outer + 7)
        until(outer + 262, outer + 2, outer + 5)
        until(outer + 2, outer - 1, outer)
        visit(outer - 1)
    elif index == 61:
        visit(0, 1535)
        head_loop(1535, 1548, 1607, (1562, 1569, 1577))
        conditional_loop(1607, 1618, 1619, 1632, 1660, 1661)
        visit(1661)
    elif index in DUAL:
        visit(0, 68)
        emit("do {")
        cond = visit(68, 68, 1891)
        emit(f"}} while ({cond});")
        visit(1891, 1997)
        emit("do {")
        until(1997, 1895, 1997)
        # Both SIMD groups reach the DXIL barrier before the waveZ == 0 branch.
        first_wave = visit(1895, 2082, 3014)
        emit(f"if ({first_wave}) {{")
        visit(2082, 2461)
        emit("do {")
        visit(2461, 2521)
        head_loop(2521, 2527, 2526)
        visit(2526, 2651)
        head_loop(2651, 2656, 2796, (2741, 2749, 2758))
        conditional_loop(2796, 2805, 2806, 2811, 2903, 2904)
        until(2904, 2460, 2461)
        visit(2460, 3014)
        emit("}")
        visit(3014)
    elif index == 79:
        skip = visit(0, 2555, 14)
        emit(f"if (!{skip}) {{")
        visit(14, 2556)
        for head, after, join, target in ((2556, 3008, 3020, 2669), (2669, 3076, 3086, 2782),
                                          (2782, 3140, 3149, 2895), (2895, 3203, 3212, 2555)):
            head_loop(head, head + 13, after, (head + 35, head + 27, head + 42))
            conditional_loop(after, join - 2, head + 72, head + 85, join - 1, join)
            visit(join, target)
        emit("}")
        visit(2555)
    elif index == 81:
        skip = visit(0, 1394, 14)
        emit(f"if (!{skip}) {{")
        for branch, entry, head, after, body, join in ((14, 1393, 1395, 1560, 1584, 1718),
                                                       (1718, 1726, 1436, 1728, 1752, 1886),
                                                       (1886, 1893, 1477, 1895, 1918, 2052),
                                                       (2052, 2059, 1518, 2061, 2084, 1394)):
            conditional_loop(branch, entry, head, head + 13, after - 1, after)
            skip = visit(after, join, body)
            emit(f"if (!{skip}) {{")
            visit(body, join)
            emit("}")
        emit("}")
        visit(1394)
    else:
        raise ValueError(f"unsupported pass {index}")
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in range(57, 82, 2):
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
