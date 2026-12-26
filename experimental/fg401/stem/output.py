"""Unroll the two-tile leaky ReLU, edge mask and FP16 stores after direct loads."""
from hashlib import sha256


# SHA-256 of the specialized source produced by matrix.convert.
PINS = {
    2: "4e2e3f6082284a9152f7330f4795a0724ad6bfd292de151b798ce7795ebc90a9",
    4: "875fe5c7493f089fe1a9906837c012b69a407a592370a53d3dfbb687c40bc28e",
    6: "de7e9678337358a622f1eb499674db7b82867adaa36981ba020314b7e6b6ca1a",
    10: "986705afe060b334f0fbbabe321b603953d80dbe1e0d43998d0c9c247688e99e",
    12: "7ffb7e21da7f93463f1257cee69a84ca3fc24afb5fd89437902cee97624b2380",
    14: "c2d4b22681171779effa1f1cf1a1d7a5c812b689f08ae89758a18d464ac847b9",
    57: "43aa16f3a72163b31b734a1c4074db0e00b6bc78be2711bac522e6af01066d35",
    59: "41f758914b65aa5c5e75c7b8552ff4383a172a08964a9c89d28e3cab415f53fa",
    86: "b275ab7a1c8da4135d360574d88a5d24a110e460071e521bde5d368edddb6b39",
    88: "82a3ad4bfd3663cb0283aa62f9b5e7b0055bac688a582ce71828e72f1ba14cc4",
    119: "c65a82ed50e260122e88cd4d6cec8e79acb5416252af15d9b8cac2c490a3018f",
}
PASSES = tuple(PINS)
# Plane count, constants slot and scratch byte offset before the one-pixel border.
LAYOUT = {
    2: (2, 2, 5032080), 4: (2, 3, 7442832), 6: (2, 4, 5032080),
    10: (2, 6, 5032080), 12: (2, 7, 7442832), 14: (2, 8, 5032080),
    57: (4, 26, 9611568), 59: (4, 27, 5032080),
    86: (3, 41, 18557488), 88: (3, 42, 7355696), 119: (3, 58, 6150320),
}


def convert(p: int, src: str) -> str:
    if p not in PINS or sha256(src.encode()).hexdigest() != PINS[p]:
        raise ValueError(f"pass {p}: unknown direct-load source")
    head, sep, _ = src.partition("    do {\n")
    planes, slot, offset = LAYOUT[p]
    if not sep or not head.endswith("        predecessor = 0u;\n    }\n") or f"uint local_10[{planes * 16}]" not in head:
        raise ValueError(f"pass {p}: unexpected output loop")

    # All following strides and offsets count half elements. The upper 16
    # lanes cover odd channels of the same pixels as the lower 16 lanes.
    row, stride = (2080, 153920) if p in (57, 59, 119) else (4128, 602688)
    lines = [head + f"""    device half *dst = reinterpret_cast<device half*>(scratch);
    const uint2 extent = constants[{slot}u].xy;
    const uint x = gid.x * 32u + (waveLane & 15u);
    const uint base = {offset // 2}u + gid.z * {planes * stride}u + (gid.y + 1u) * {row}u + (x + 1u) * 16u + (waveLane >> 4);
    const float slope = as_type<float>(0x3e4ccccdu);"""]
    for tile in range(2):
        lines.append(f"    const bool valid{tile} = x + {tile * 16}u < extent.x && gid.y < extent.y;")
        for plane in range(planes):
            for channel in range(8):
                idx = (tile * planes + plane) * 8 + channel
                delta = plane * stride + tile * 256 + channel * 2
                value = f"out{idx}"
                lines.append(f"    const float {value} = as_type<float>(local_10[{idx}u]);")
                # Preserve the ordered comparison, FP32 multiply, and the
                # explicit FP16 round-trip preceding the final FP16 store.
                lines.append(f"    dst[base + {delta}u] = valid{tile} ? "
                             f"half(float(half({value} > 0.0f ? {value} : {value} * slope))) : half(0.0f);")
    return "\n".join(lines + ["}", ""])
