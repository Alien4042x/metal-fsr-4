"""Generate two native Metal kernels for the pinned full FG401 shader 176."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
from structured import convert
from metal import TailGenerator, name, strip_type

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / ".local/fg401/native176"
IR = "8ba3aa2ec811706633f2bfb23bec6d349ea3710afaf2cf587c27fdf7dc989baf"
DXIL = "c6ffa24af4df57080637bd2e87eb1050765c28cd0f082d464592984b4eeb7282"
BASE = "15047ec35a29ad7477ad0bb2a2df30dd01cc11aa62d94c43c4492072df66e4f3"


RESIDENT = "f3e83efd1f284c8b7a776241f9ee6bd73c1d6a0c800241b297d19f752c9d80fd"
DIRECT = "20e527c41d3bc9d8805e502c245f2a9bf336fcbed2f3d6984be3cded74d6632b"
DIRECT_RESIDENT = "4452cde9077d1ab80e62873abe65b41e906660fb9f09b19aaf1555aea4cd1b3c"
LAYOUTS = {"original": (BASE, RESIDENT), "combined": (BASE, DIRECT_RESIDENT),
           "direct": (DIRECT, DIRECT_RESIDENT), "loops": (BASE, DIRECT)}


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def chains(g):
    """Only keep complete 16x16 accumulators with one use in the same basic block."""
    uses = Counter(v for line in g.lines for v in re.findall(r"%[\w.]+", line.split(";",1)[0]))
    runs = []
    previous = None
    for op in g.report["sequences"]:
        if op["operation"] == "load":
            continue
        if op["operation"] != "matmul":
            previous = None
            continue
        start = op["lines"][0]
        acc = [c[k] for c in op["calls"][8:12] for k in ("arg0", "arg1")]
        if (previous and previous["matrix_opcode"] == op["matrix_opcode"] and
                g.block_for_line[previous["lines"][0]] == g.block_for_line[start] and
                acc == [c["result"] for c in previous["calls"] if c["phase"] == 2] and
                len(set(acc)) == 8 and all(uses[v] == 2 for v in acc)):
            runs[-1].append(start)
        else:
            runs.append([start])
        previous = op
    return [run for run in runs if len(run)>1]


class Resident(TailGenerator):
    def __init__(self, text):
        super().__init__(text, 176)
        self.runs = chains(self)
        need([len(run) for run in self.runs] == [18,18], "unexpected pass 176 chains")
        self.positions = {line:(run[0], i, len(run)) for run in self.runs for i,line in enumerate(run)}

    def emit_matmul(self, group):
        key = group["lines"][0]
        if key not in self.positions:
            return super().emit_matmul(group)
        first, index, length = self.positions[key]
        need(group["matrix_opcode"] == 7, "unexpected matrix format")
        self.temporary("matrix")  # Keep the remaining reference temporaries stable.
        inputs = [strip_type(c[k]) for c in group["calls"][:12] for k in ("arg0","arg1")]
        def line(s):
            self.emit("        "+s)
        for slot in range(8):
            addr = self.packed_row_major(slot)
            line(f"mmaA[{addr}] = half(as_type<float>({inputs[slot]}));")
            line(f"mmaB[{addr}] = half(as_type<float>({inputs[slot+8]}));")
            if index == 0:
                line(f"mmaC[{addr}] = as_type<float>({inputs[slot+16]});")
        line("simdgroup_barrier(mem_flags::mem_threadgroup);")
        # Four jointly held SIMD tiles. Retain the reference's K order, input
        # conversions and FP32 accumulation. No cross-block live values.
        for r in (0,8):
            for c in (0,8):
                acc = f"chain{first}_{r}_{c}"
                if index == 0:
                    line(f"simdgroup_float8x8 {acc};")
                    line(f"simdgroup_load({acc}, mmaC + {r*16+c}, 16);")
                line("for (uint k = 0u; k < 16u; k += 8u) {")
                line("    simdgroup_half8x8 lhs, rhs;")
                line(f"    simdgroup_load(lhs, mmaA + {r*16} + k, 16);")
                line(f"    simdgroup_load(rhs, mmaB + k * 16u + {c}, 16);")
                line(f"    simdgroup_multiply_accumulate({acc}, lhs, rhs, {acc});")
                line("}")
                if index == length-1:
                    line(f"simdgroup_store({acc}, mmaResult + {r*16+c}, 16);")
        # Synchronize reads before the next overwrite of shared A/B. The
        # last step also makes the result visible to all lanes for unpacking.
        line("simdgroup_barrier(mem_flags::mem_threadgroup);")
        if index == length-1:
            outputs = [c for c in group["calls"] if c["phase"] == 2]
            for slot, call in enumerate(outputs):
                self.assignment(name(call["result"]),f"as_type<uint>(mmaResult[{self.packed_row_major(slot)}])")
            line("simdgroup_barrier(mem_flags::mem_threadgroup);")


def generate(work, dest, layout="original"):
    dxil = work / "fg-shader-176.bin"
    need(sha(dxil.read_bytes())==DXIL, "wrong pass 176 DXIL")
    text = dxil.with_suffix(".bin.ll").read_text().rstrip("\0")
    need(sha(text.encode())==IR, "wrong disassembly")
    baseline = TailGenerator(text,176).generate()
    need(sha(baseline.encode())==BASE, "native reference differs from historical baseline")
    candidate = Resident(text)
    result = candidate.generate()
    skipped = sum(len(run)-1 for run in candidate.runs)
    need(baseline.count("mmaC[")-result.count("mmaC[")==8*skipped, "unexpected staging count")
    need(baseline.count("simdgroup_barrier")-result.count("simdgroup_barrier")==skipped, "unexpected barrier count")
    need(result.count("simdgroup_float8x8 chain")==8, "wrong tile accumulator count")
    if layout == "loops":
        result = convert(baseline)
        skipped = 0
    if layout == "direct":
        baseline = convert(baseline)
    if layout in ("combined", "direct"):
        result = convert(result)
    hashes = sha(baseline.encode()), sha(result.encode())
    need(hashes == LAYOUTS[layout], "unexpected pass 176 Metal source")
    dest.mkdir(exist_ok=True,parents=True)
    metadata = dict(shader=176, dxil=DXIL, ir=IR, layout=layout, reference=hashes[0], resident=hashes[1],
                    chains=candidate.runs if skipped else [], skipped_round_trips=skipped)
    for key,source in (("reference",baseline),("resident",result)):
        (dest/(key+".metal")).write_text(source)
    (dest/"kernels.json").write_text(json.dumps(metadata,indent=2)+"\n")
    print(json.dumps(metadata))


if __name__=="__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("work",type=Path,help="work directory from the reference translation")
    args.add_argument("--out",type=Path)
    args.add_argument("--layout", choices=LAYOUTS, default="original")
    options=args.parse_args()
    default = OUT if options.layout == "original" else OUT / options.layout
    generate(options.work, options.out or default, options.layout)
