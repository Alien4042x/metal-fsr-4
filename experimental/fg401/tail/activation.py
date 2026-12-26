"""Keep B and C tiles in SIMD-group matrices in three pinned E4M3 shaders."""
from collections import Counter
from hashlib import sha256
import re


PINS = {
    166: "21c31d06b180f7401de68841e1739d0db3322e42df1247e968314645ef3dfbf7",
    176: "a9545ff6fbd829f0549b584a42e502a9c9ce9965825b95add353e62c589414e1",
    186: "1fa4ef0d4baee28bbb74bee7e1cf749237303f8beb16b7121dc888259c2cae35",
}
PASSES = tuple(PINS)
# Each entry identifies a chain of 16x16 accumulations, in original site order.
CHAINS = {
    166: tuple(4 * half + row for row in range(4) for half in (0, 1) * 3) * 4,
    176: (0,) * 18 + (1,) * 18 + tuple(range(2, 10)) * 4 + tuple(range(10, 14)) * 8
         + tuple(i for i in range(14, 26) for _ in range(4)),
    186: tuple(range(4)) * 3,
}
TILES = ((0, 0), (0, 8), (8, 0), (8, 8))
BARRIER = "        simdgroup_barrier(mem_flags::mem_threadgroup);"
SCRATCH = re.compile(r"as_type<uint>\(fg401_decode_fp8\(\(scratch\[\(\(\((v\d+) \+ "
                     r"\(\(waveLane \+ 0u\) & 15u\) \* (16|32) ")
# All nonzero finite E4M3 numbers are exact normal half values. Rebase the
# exponent by eight, preserving both zeros and the decoder's unsigned NaN.
DECODE = """static inline half fg401_activation(uchar bits) {
    ushort mag = ushort(bits & 127u);
    ushort sign = ushort((bits & 128u) << 8u);
    ushort value = ushort((mag << 7u) + 0x2000u);
    if (mag < 8u) value = as_type<ushort>(half(mag) * half(0.001953125f));
    return mag == 127u ? half(NAN) : as_type<half>(ushort(sign | value));
}
"""


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def activation_rows(base, stride):
    # The pinned scratch bases are multiples of 16. Two lanes cover one
    # contiguous row. Load the resulting B tiles transposed below.
    yield "        {"
    yield f"            uint off = {base} + (waveLane >> 1u) * {stride}u + (waveLane & 1u) * 8u;"
    for i in range(2):
        yield f"            uchar4 q{i} = as_type<uchar4>(scratch[(off + {4*i}u) >> 2u]);"
        values = ", ".join(f"fg401_activation(q{i}.{x})" for x in "xyzw")
        yield f"            activationRows[2u * waveLane + {i}u] = half4({values});"
    yield "        }"


def operation(a, stride, b, chain, new_b, transposed, first, last):
    """Emit the same two K steps with stable names for values spanning sites."""
    if new_b or first:
        yield BARRIER
    for r, c in TILES:
        if first:
            name = f"acc{chain}_{r}{c}"
            yield f"        simdgroup_float8x8 {name};"
            yield f"        simdgroup_load({name}, mmaC + {16*r+c}, 16);"
        if new_b:
            name = f"act{b}_{r}{c}"
            offset = 16*c+r if transposed else 16*r+c
            flag = ", ulong2(0), true" if transposed else ""
            yield f"        simdgroup_half8x8 {name};"
            yield f"        simdgroup_load({name}, mmaB + {offset}, 16{flag});"
    for k in (0, 8):
        yield "        {"
        yield "            simdgroup_half8x8 a0, a8;"
        for r in (0, 8):
            yield f"            simdgroup_load(a{r}, decoded + {a} + {stride*r+k}u, {stride});"
        for r, c in TILES:
            name = f"acc{chain}_{r}{c}"
            yield f"            simdgroup_multiply_accumulate({name}, a{r}, act{b}_{k}{c}, {name});"
        yield "        }"
    if last:
        for r, c in TILES:
            yield f"        simdgroup_store(acc{chain}_{r}{c}, mmaResult + {16*r+c}, 16);"
    if new_b or first or last:
        yield BARRIER


def convert(p: int, src: str) -> str:
    need(p in PINS and sha256(src.encode()).hexdigest() == PINS[p], f"unknown matrix PSO {p}")
    lines = src.splitlines()
    sites = [i for i, line in enumerate(lines) if "simdgroup_load(a0," in line]
    need(len(sites) == len(CHAINS[p]), "incomplete matrix schedule")
    defs = {m[1]: (i, m[2]) for i, line in enumerate(lines)
            if (m := re.fullmatch(r"        (v\d+) = (.*);", line))}
    uses = Counter(re.findall(r"\bv\d+\b", src))
    remaining = Counter(CHAINS[p])
    prev, cache, removed = {}, {}, set()
    for j, (m, chain) in enumerate(zip(sites, CHAINS[p])):
        need(lines[m-12] == lines[m+14] == lines[m+23] == BARRIER, "wrong barriers")
        stages = lines[m-28:m-12]
        b_regs = re.findall(r"half\(as_type<float>\((v\d+)\)\);", "\n".join(stages))
        c_regs = re.findall(r"= as_type<float>\((v\d+)\);", "\n".join(stages))
        result = re.findall(r"(v\d+) = as_type<uint>\(mmaResult\[", "\n".join(lines[m+15:m+23]))
        need(len(b_regs) == len(c_regs) == len(result) == 8, "wrong matrix slots")
        a_match = re.fullmatch(r" +simdgroup_load\(a0, decoded \+ (v?\d+) \+ 0u \+ k, (16|64)\);", lines[m])
        need(a_match, "unknown A layout")
        a, stride = a_match[1], int(a_match[2])
        need(lines[m+2].strip() == f"simdgroup_load(a8, decoded + {a} + {8*stride}u + k, {stride});",
             "wrong A second tile")

        first = chain not in prev
        remaining[chain] -= 1
        last = remaining[chain] == 0
        local = p == 166 or (p == 176 and j >= 100)
        if local:
            bank = chain if p == 166 else chain - 14
            for slot, (reg, out) in enumerate(zip(c_regs, result)):
                addr = f"local_10[{8*bank + slot}u]"
                need(lines[m-36+slot].strip() == f"{reg} = {addr};" and
                     lines[m+24+slot].strip() == f"{addr} = {out};", "wrong accumulator bank")
                need(uses[reg] == uses[out] == 3, "unexpected local consumer")
                if not first:
                    removed.add(m-36+slot)
                if not last:
                    removed.add(m+24+slot)
        elif not first:
            need(c_regs == prev[chain] and all(uses[reg] == 3 for reg in c_regs),
                 "broken accumulator chain")
        prev[chain] = result

        values = tuple(defs[reg][1] for reg in b_regs)
        scratch = SCRATCH.match(values[0])
        if scratch:
            # Avoid keeping eighteen tiles live across the two long PSO 176 chains.
            key = ("scratch", scratch[1], scratch[2], chain if p == 176 else None)
            for slot, reg in enumerate(b_regs):
                lane = f"(waveLane + {32*slot}u)"
                addr = f"(({scratch[1]} + ({lane} & 15u) * {scratch[2]} + ({lane} >> 4) * 1u))"
                word = f"(scratch[({addr} & ~3u) >> 2] >> ({addr} & 3u) * 8u)"
                need(values[slot] == f"as_type<uint>(fg401_decode_fp8({word} & 0xffu))" and
                     uses[reg] == (6 if p == 186 else 3), "unrecognized scratch load")
                removed.add(defs[reg][0])
        elif p == 176 and 36 <= j < 68:
            key = tuple(f"local_8[{8*((j-36)//8)+i}u]" for i in range(8))
            need(values == key, "unknown local activation")
        else:
            need(p == 176 and j >= 68, "unknown B layout")
            key = tuple(b_regs)
        new_b = key not in cache
        b = cache.setdefault(key, j)
        block = []
        if new_b:
            block.extend(activation_rows(*scratch.groups()) if scratch else stages[::2])
        if first:
            block.extend(stages[1::2])
        block.extend(operation(a, stride, b, chain, new_b, bool(scratch), first, last))
        if last:
            block.extend(lines[m+15:m+24])
        lines[m-28] = "\n".join(block)
        removed.update(range(m-27, m+24))
    need(len(cache) == {166: 24, 176: 52, 186: 3}[p], "unexpected B reuse")
    out = "\n".join(line for i, line in enumerate(lines) if i not in removed) + "\n"
    out = out.replace("    threadgroup half mmaB[256];",
                      "    threadgroup half4 activationRows[64];\n"
                      "    threadgroup half *mmaB = reinterpret_cast<threadgroup half*>(activationRows);")
    return out.replace("kernel void ", DECODE + "kernel void ")
