"""M4 Pro experiment: share direct half loads, keep FP32 fragments through stores."""
from hashlib import sha256
import re


PINS = {
    156: "9b0de4b233663f7f83a91c8af83c2e039fbf683ef1043aec3d993626246ccf5d",
    188: "e9ae8ff55539eedaa11ecde7f40517a8e40457ca24d7699d938defa9f5026bb1",
}
PASSES = tuple(PINS)
# Original byte-address variables for the bias vectors, by output plane.
BIAS = {156: ("v16", "v74", "v132"), 188: ("v15",)}
TILES = ((0, 0), (0, 8), (8, 0), (8, 8))
COORDS = """        // M4 Pro, same fragment mapping as residual.py. Adapted from
        // MLX BaseMMAFrag<T,8,8>::get_coord. Copyright © 2024 Apple Inc.
        // MIT license, see experimental/mlx-fragment-store/LICENSE-MLX.txt.
        const uint row=((waveLane>>2)&4)+((waveLane>>1)&3);
        const uint col=((waveLane>>2)&2)*2+(waveLane&1)*2;"""


def initialize(p, bank):
    base = BIAS[p][bank // 8 % len(BIAS[p])]
    for r, c in TILES:
        name = f"acc{bank}_{r}{c}"
        yield f"        simdgroup_float8x8 {name};"
        for e in range(2):
            yield (f"        {name}.thread_elements()[{e}] = "
                   f"as_type<float>(initializer[({base} >> 2) + row + {r}u]);")


def operation(lines, cache):
    # The pinned region contains no device writes. Every SSA base is immutable
    # here. Include the stride, offset, transpose and K in the load identity.
    for k in (0, 8):
        names = {}
        for line in lines[2:6]:
            operand, args = line.strip()[len("simdgroup_load("):-2].split(", ", 1)
            args = args.replace("+ k,", f"+ {k}u,")
            if args not in cache:
                name = cache[args] = f"frag{len(cache)}"
                yield f"        simdgroup_half8x8 {name};"
                yield f"        simdgroup_load({name}, {args});"
            names[operand] = cache[args]
        for line in lines[6:10]:
            yield re.sub(r"\b[ab][08]\b", lambda m: names[m[0]], line[4:])


def output(p):
    # Store only after *all* the reads from scratch. Two elements per lane
    # are adjacent pixels of one channel in an 8x8 fragment.
    yield "        device uchar *dst = reinterpret_cast<device uchar*>(scratch);"
    yield "        const uint2 extent = constants[74].xy;"
    yield "        const uint x = gid.x * 32u + col;"
    yield "        const uint y = gid.y;"
    yield "        const uint base = gid.z*3u*2097664u + (y+1)*7712u + (x+1)*16 + row;"
    planes = len(BIAS[p])
    for bank in range(0, 16 * planes, 8):
        tile, plane = divmod(bank // 8, planes)
        for r, c in TILES:
            for e in range(2):
                dx = tile * 16 + c + e
                off = plane * 2097664 + dx * 16 + r
                value = f"acc{bank}_{r}{c}.thread_elements()[{e}]"
                expr = f"uchar(fg401_canonical(fg401_encode_fp8({value}, true)))"
                yield (f"        dst[base+{off}u] = (x+{dx}u<extent.x && y<extent.y) "
                       f"? {expr} : uchar(0);")


def convert(p: int, src: str) -> str:
    if p not in PINS or sha256(src.encode()).hexdigest() != PINS[p]:
        raise ValueError(f"pass {p}: unknown tiles source")
    head, _, body = src.partition("    { // block 0\n")
    block, _, tail = body.partition("        predecessor = 0u;\n")
    lines = block.splitlines()
    result = ["    { // block 0", COORDS]
    cache = {}
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == "for (uint k=0; k<16; k+=8) {":
            result.extend(operation(lines[i:i+11], cache))
            i += 11
        elif m := re.fullmatch(r"        v\d+ = local_10\[(\d+)u\];", line):
            result.extend(initialize(p, int(m[1])))
            # Eight reads, eight writes, publish, four declarations and loads.
            i += 25
            if "simdgroup_barrier" in lines[i]:
                i += 1
        elif line.startswith("        simdgroup_store("):
            if p == 188:
                # The downstream LDS exchange expects the original lane layout.
                result.extend(lines[i:i+22])
            i += 22
        else:
            # Keep all address calculations. Drop obsolete scalar copies of
            # direct matrix loads and the old bias unpacking into local_10.
            if not (line.startswith("        local_10[") or
                    re.match(r"        v\d+ = (?:initializer\[|as_type<|v\d+;)", line)):
                result.append(line)
            i += 1
    if p == 188:
        result.extend(["        predecessor = 0u;", tail.rstrip()])
    else:
        result.extend(output(p))
        result.extend(["    }", "}"])
    body = "\n".join(result) + "\n"
    used = set(re.findall(r"\b\w+\b", body))
    # Drop unused kernel locals, including the former staging arrays.
    prefix, sep, locals_ = head.partition("    threadgroup half mmaA[256];\n")
    if not sep or "mmaA" in used:
        raise ValueError(f"pass {p}: unexpected staging arrays")
    keep = []
    for line in locals_.splitlines(keepends=True):
        decl = re.match(r"    (?:threadgroup )?\w+ (\w+)", line)
        if not decl or decl[1] in used:
            keep.append(line)
    return prefix + "".join(keep) + body
