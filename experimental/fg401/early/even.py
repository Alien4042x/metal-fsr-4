"""Generate Metal for the eight FP16 FG 4.0.1 residual passes, PSO 92..106."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

FG = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FG))
from native176 import structured
from native176.metal import TailGenerator, name


# SHA-256 of IR (without trailing NUL), state machine, direct loops.
PINS = {
    92: ("9cb2862f95dcf7dd55b15383b6cf0b7403aee5015463ad3ced3b6ad666f39ab6",
          "fab5714e22d591366d0cea027e77f586c89233ce42f7529e2f15332f43b9aa90",
          "32001e4b7aaf5860632959478c103f080e805af014118b5d4078c692428afaca"),
    94: ("2b2e80d3002fd3421ea8805609524618434071a49f3e518cc00fc6a34536c497",
          "52cea70a0dd2c0a10d666aa7351403e3c7ae2c0f2dd791d3cf77d87689661b92",
          "d2dd25399c10ffacd6b9d0c28a72dd6de5f49d306e6bda6cc16f554afb686df7"),
    96: ("b86038f4c2c8d2f43314089100b777615a2844fff52460caa30d1364e7626a1e",
          "bb0f088f8028ff88fe1f3b77bd765a174826ae72746f93c8a7627f1a30432d5f",
          "7f9bb063ad618d56270630c0fb7c6e434e62c312348bb46d8c77b64e95a77364"),
    98: ("f29379384f98d07185613bdd4879851c3212b1ade8940e989a02566c534ca107",
          "e556d55b140f60cd9012ef7394af58665c735ade7e22ecc04109da6fa759facc",
          "33925bc9a1535b21acbdb965b08b14d7f37bc61090362bf794b152f167bc570f"),
    100: ("5f7317bf5e7ee129e88cfb94ceadb69cabc728658f67d61772d00cad20639ec6",
          "f7d9d37f93022985842ea9ae19e88488426fe633ffb17e007d00666430edead3",
          "73bbb6c19e30b17f3ed6274808b1ca64c11bac2257b726cb94c209d32744a184"),
    102: ("1e4919ffb71808b9be45dd62d186edc478e5330ffde4edce52e25b226a4748b9",
          "3b7b53c78511a0d686ad8409fc8676f606abb5d58cf5958abe320fc0c96e1be8",
          "a79afadeaaa3884893f2b566a34bc48fb31a68a1d90783f2bae5ad6f5b11431c"),
    104: ("b2b63a44dedf70bf4b0274171ab57bc04a9e609f680bcf9b1abae2ab0d8d334b",
          "ba8cafba3f599d82deb07d703d05ca49d494bf882f3ff9187e9a7637614526f5",
          "c67799a2dd9be500ca48bdf22ebdfb5346102c0c34381f801268bb0542def47f"),
    106: ("592ca64d471efda9855d1e567fbe774a0e16c2d333dd7f76fa71ffb93c7a326f",
          "cc67e27820cd4679be2832b7b28c00c9b387cdf54f111dde34135f0c2c5fa5b8",
          "58e8e14421b1c894368b313e5f37aba1a57eb93e0e5d78596c3987244899b475"),
}


class ResidualGenerator(TailGenerator):
    # This predicate branches to the identity or 0.2 * value, with a PHI
    # selecting the result. It must remain in scope after the defining block.
    compare = re.compile(r"fcmp fast ogt float (%\d+), 0\.000000e\+00")

    def _type_of_rhs(self, rhs):
        return "bool" if self.compare.fullmatch(rhs) else super()._type_of_rhs(rhs)

    def _emit_scalar(self, no, line):
        target, _, rhs = line.strip().partition(" = ")
        match = self.compare.fullmatch(rhs)
        if match:
            self.assignment(name(target), f"{name(match[1])} > 0.0f", "bool")
        else:
            super()._emit_scalar(no, line)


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

    # The two 16x16 outputs have independent accumulators. All 108 MMA
    # operations run on the full wave before the per-lane branches below.
    visit(0, 10814)
    emit("do {")
    visit(10814, 10872)
    begin_loop(10872, 10878, 10877)
    visit(10878, 10872)
    emit("}")
    visit(10877, 11002)
    begin_loop(11002, 11007, 11147)
    positive = visit(11007, 11092, 11100)
    emit(f"if ({positive}) {{")
    visit(11092, 11109)
    emit("} else {")
    visit(11100, 11109)
    emit("}")
    visit(11109, 11002)
    emit("}")

    outside = visit(11147, 11156, 11255)
    emit(f"if ({outside}) {{")
    visit(11156, 11157)
    begin_loop(11157, 11162, 11254)
    visit(11162, 11157)
    emit("}")
    visit(11254, 11255)
    emit("}")
    done = visit(11255, 10813, 10814)
    emit(f"}} while (!{done});")
    visit(10813)
    if blocks:
        raise ValueError(f"pass {index}: unvisited blocks {list(blocks)}")
    return "\n".join(lines) + "\n}\n"


def generate(work: Path, dest: Path):
    shaders = json.loads((FG / "shader_manifest.json").read_text())["shaders"]
    manifest = {row["id"]: row for row in shaders}
    outputs = {}
    for index in range(92, 107, 2):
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
