"""Keep PSO 154's four interleaved 16x16 accumulators in SIMD-group matrices."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

if __package__:
    from . import even
else:
    import even


PIN = "711c13714428dcf44e2fa275fe021e682a97c7c24ad3315e3624a685b538c7fa"
BARRIER = "        simdgroup_barrier(mem_flags::mem_threadgroup);"
# Bases in local_10[32], in execution order. Each group is eight consecutive
# elements per lane. Nine repetitions update each group eighteen times.
ORDER = (0, 16, 0, 16, 8, 24, 8, 24) * 9
TILES = ((0, 0), (0, 8), (8, 0), (8, 8))


def need(condition, reason):
    if not condition:
        raise ValueError(f"pass 154: {reason}")


def matrices(bank, first, last):
    """Reuse the two A and two B tiles at each K while retaining K order."""
    prefix = f"acc{bank}_"
    if first:
        for r, c in TILES:
            name = f"{prefix}{r}_{c}"
            yield f"        simdgroup_float8x8 {name};"
            yield f"        simdgroup_load({name}, mmaC + {16*r+c}, 16);"
    yield "        for (uint k = 0u; k < 16u; k += 8u) {"
    yield "            simdgroup_half8x8 a0, a8, b0, b8;"
    for offset in (0, 8):
        yield f"            simdgroup_load(a{offset}, mmaA + {16*offset} + k, 16);"
        yield f"            simdgroup_load(b{offset}, mmaB + k * 16u + {offset}, 16);"
    for r, c in TILES:
        name = f"{prefix}{r}_{c}"
        yield f"            simdgroup_multiply_accumulate({name}, a{r}, b{c}, {name});"
    yield "        }"
    if last:
        for r, c in TILES:
            yield f"        simdgroup_store({prefix}{r}_{c}, mmaResult + {16*r+c}, 16);"


def convert(source):
    """Rewrite only the pinned straight-line region preceding the output loops."""
    lines = source.splitlines()
    markers = [i for i, line in enumerate(lines) if "for (uint matrixRow" in line]
    need(len(markers) == len(ORDER), "wrong matrix count")
    uses = Counter(re.findall(r"\bv\d+\b", source))
    result = []
    cursor = 0
    counts = Counter()
    for step, (m, bank) in enumerate(zip(markers, ORDER, strict=True), 1):
        # The pinned generator emits eight local reads, 8 x (A,B,C), a fence,
        # 13 matrix-loop lines, a fence, eight result reads, a fence, eight writes.
        start, end = m - 33, m + 31
        need(cursor <= start and end <= len(lines), "incomplete matrix")
        between = lines[cursor:start]
        if cursor:
            need(not any("local_10" in line or "mma" in line or "{" in line or "}" in line
                         for line in between), "intervening access or control flow")
        result.extend(between)
        cursor = end
        reads, staging = lines[start:start+8], lines[start+8:m-1]
        unpack, writes = lines[m+14:m+22], lines[m+23:end]
        need(lines[m-1] == lines[m+13] == lines[m+22] == BARRIER, "missing barrier")
        need(lines[m+2].strip() == f"simdgroup_float8x8 matrix{step}Accumulator;", "matrix order")
        for slot in range(8):
            addr = even.TailGenerator.packed_row_major(slot)
            local = f"local_10[{bank+slot}u]"
            src = reads[slot].strip().split(" ")[0]
            dst = unpack[slot].strip().split(" ")[0]
            need(uses[src] == uses[dst] == 3, "unexpected accumulator consumer")
            need(reads[slot] == f"        {src} = {local};" and
                 writes[slot] == f"        {local} = {dst};", "accumulator slot mismatch")
            need(staging[3*slot+2] == f"        mmaC[{addr}] = as_type<float>({src});" and
                 unpack[slot] == f"        {dst} = as_type<uint>(mmaResult[{addr}]);", "lane layout")

        counts[bank] += 1
        first, last = counts[bank] == 1, counts[bank] == 18
        if first:
            result.extend(reads)
        result.extend(line for i, line in enumerate(staging) if first or i % 3 != 2)
        result.append(BARRIER)
        result.extend(matrices(bank, first, last))
        # Finish reading A/B before the next stage overwrites them. At the end
        # of a chain this also makes the four result tiles visible to all lanes.
        result.append(BARRIER)
        if last:
            result.extend(unpack)
            result.append(BARRIER)
            result.extend(writes)
    result.extend(lines[cursor:])
    need(counts == {0: 18, 8: 18, 16: 18, 24: 18}, "incomplete chains")
    need(sha256(source.encode()).hexdigest() == even.PINS[154][2], "unrecognized direct loops")
    return "\n".join(result) + "\n"


def verify(dest: Path):
    for folder, expected in (("loops", even.PINS[154][2]), ("resident", PIN)):
        data = (dest / folder / "154.metal").read_bytes()
        need(sha256(data).hexdigest() == expected, f"wrong {folder} SHA-256")
    return {154: PIN}


def generate(dest: Path):
    source = (dest / "loops/154.metal").read_bytes().decode()
    data = convert(source).encode()
    need(sha256(data).hexdigest() == PIN, "unexpected generated source")
    (dest / "resident").mkdir(exist_ok=True)
    (dest / "resident/154.metal").write_bytes(data)
    return verify(dest)
