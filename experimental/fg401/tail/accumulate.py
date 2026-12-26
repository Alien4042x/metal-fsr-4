"""Retain interleaved FP32 accumulators across direct-load matrix sites."""
from collections import Counter
from hashlib import sha256
import re


# SHA-256 of the specialized source produced by matrix.convert, before this pass.
PINS = {
    154: "ff1b6b4d76b714a21f75a5a4dfa3ef6016c8372b3cb0020dd6a2ecdba02833fa",
    156: "34864439b80ce378b75d95056cf69d9115f11df35dc20f7bb7202d79d166010c",
    188: "848c07427a85b524b79f907103cc997a37c6b1c1c46f0022e705eeeecbf2831b",
}
PASSES = tuple(PINS)
# Each bank holds eight lane values, i.e. one 16x16 matrix across 32 lanes.
ORDER = {
    154: (0, 16, 0, 16, 8, 24, 8, 24) * 9,
    156: (0, 24, 0, 24, 8, 32, 8, 32, 16, 40, 16, 40) * 4,
    188: (0, 8) * 18,
}
BARRIER = "        simdgroup_barrier(mem_flags::mem_threadgroup);"
TILE = re.compile(r"\bc([08][08])\b")


def convert(p: int, src: str) -> str:
    """Keep A/B addresses, transposes, loop order and first/last lane transfers."""
    if p not in PINS or sha256(src.encode()).hexdigest() != PINS[p]:
        raise ValueError(f"pass {p}: unknown direct-load source")
    return keep_chains(p, src, ORDER[p])


def keep_chains(p, src, order):
    """The caller pins the source bytes and supplies one bank per MMA site."""
    lines = src.splitlines()
    sites = [i for i, line in enumerate(lines) if line.strip() == "simdgroup_float8x8 c00;"]
    remaining = Counter(order)
    seen = set()
    result = []
    cursor = 0
    for i, bank in zip(sites, order, strict=True):
        # matrix.tiles is enclosed by an extra scope. Lift its four C tiles
        # into the enclosing straight-line block, leaving A/B scoped to K.
        start, end = i - 18, i + 42
        between = lines[cursor:start]
        if cursor and any(re.search(r"local_10|mma|[{}]", line) for line in between):
            raise ValueError(f"pass {p}: intervening access or control flow")
        result.extend(between)
        cursor = end
        if not (lines[i-2] == lines[i+24] == lines[i+33] == BARRIER and
                lines[i-1].strip() == "{" and lines[i+23].strip() == "}" and
                all("device const half*" in s for s in lines[i+10:i+14])):
            raise ValueError(f"pass {p}: unexpected matrix layout")
        for slot in range(8):
            local = f"local_10[{bank+slot}u]"
            if not (lines[start+slot].endswith(f" = {local};") and
                    lines[i+34+slot].strip().startswith(f"{local} = ")):
                raise ValueError(f"pass {p}: unexpected bank at line {i+1}")

        def emit(begin, stop):
            for line in lines[i+begin:i+stop]:
                result.append(TILE.sub(rf"acc{bank}_\1", line[4:]))

        if bank not in seen:
            seen.add(bank)
            result.extend(lines[start:i-1])  # local -> mmaC, then publish
            emit(0, 8)  # declare and load the four tiles
            if len(seen) < len(remaining):
                result.append(BARRIER)  # finish reading before reusing mmaC
        emit(8, 19)  # original K loop, including all direct half loads
        remaining[bank] -= 1
        if not remaining[bank]:
            emit(19, 23)  # store the four tiles
            result.extend(lines[i+24:end])  # fence, unpack, fence, local writes
    result.extend(lines[cursor:])
    return "\n".join(result) + "\n"


def output154(src):
    """Emit the pinned 2 x 2 final ReLU, padding mask and FP16 store by lane."""
    head, sep, _ = src.partition('    do {\n    { // block 7282')
    if not sep or head.count('        local_10[31u] = ') != 2:
        raise ValueError('unexpected 154 output loop')
    stores = [head, '''    device half *dst=reinterpret_cast<device half*>(scratch);
    const uint2 extent=constants[73].xy;
    const uint x=gid.x*32+(waveLane&15u);
    const uint y=gid.y;
    const uint base=25027392u/2+(y+1)*15392u+(x+1)*16+(waveLane>>4);''']
    for tile in range(2):
        for plane in range(2):
            for i in range(8):
                idx = (tile*2+plane)*8+i
                off = plane*8342464 + tile*256 + 2*i
                stores.append(f'    dst[base+{off}u]=(x+{tile*16}u<extent.x && y<extent.y) ? '
                              f'half(max(as_type<float>(local_10[{idx}]),0.f)) : half(0.f);')
    return '\n'.join(stores + ['}', ''])
