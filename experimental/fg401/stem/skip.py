"""Unroll the two FP16 output tiles of the pinned FG 4.0.1 residual kernels."""
from hashlib import sha256
import re


PINS = {
    92: "68e2910fae8df13dafdbb3907bc0fe74b55218173fc178e89a2c66bbef8dfc97",
    94: "a9d599a4c445d243fa2085d8093baea635765748423d4e86bd5b1ad11f1c04ca",
    96: "951dafde9358ea15f57485b04313663025db9083a8d7c7f612e056e42aa3fa81",
    98: "6b2aa11347190f5f2765d6663eb3b8d7c2849ece9fde7059da8eee687b750161",
    100: "d2a6002b0c73400c0b4ddd5956ef7ad165a14ce258dda943948fc9ff1ce92098",
    102: "1810eb5ea28502c2729369ed32ead79977c2cf4e14dda3230e38f4312ac2db38",
    104: "124f138709c65941bbd646fae80087175b519b2174c3c2bc6fdd36df0f71885c",
    106: "67458a64dc1e9cb8199407787140b24b608116d7e675e0676d0d54680f475726",
    121: "870aa667609916b8845b5de242bc73c5679430b3a4eb6352e39333156bb58a94",
    124: "11a15ec6492ee2e02acee58b34a1be8d33bf9d31882d61c4e7ea25b615041c1c",
    127: "3562011760ea0e884ba6e832423d6db3fd51596548731f1c7e50632315a925d4",
    130: "ac53eca33170bcc71d3c3bde8b54fa94ed53c79340417054966550d922a6b48a",
    133: "b795a79f044050275f7a3025d67cd283092ae8baf191f327c8c96bec963e9a48",
    136: "328aa06c5174a7b8b17828abf6ff8deb7e6eaadbdd4cc88831d1aa204d4d72b0",
    139: "c5be37d9291e96eb4cec499fcaf32f0a7f03d822cd2c8a8bacc3712a1d6249af",
    142: "64ca0bd7bc5809622f5ab719f4b0a1522b7949789153653fa3a1876ab2ff81ac",
}
PASSES = tuple(PINS)


def convert(p: int, src: str) -> str:
    """Keep the original matrix code and write both 16x16 output tiles by lane."""
    if p not in PINS or sha256(src.encode()).hexdigest() != PINS[p]:
        raise ValueError(f"unknown matrix PSO {p}")
    head, sep, body = src.partition("    do {\n")
    if not sep or not body.startswith(f"    {{ // block {10814 if p < 121 else 5468}\n"):
        raise ValueError(f"pass {p}: unexpected output loop")
    # Read the two byte bases from this pass. In particular, pass 92 reads
    # from a third tensor before the alternating input/output pair begins.
    read, write = map(int, re.findall(r" = v\d+ \+ (\d{7,})u;", body))
    slot, second = re.findall(r" = constants\[(\d+)u\]\[[01]\];", body)
    if slot != second or read == write or (read | write) & 1:
        raise ValueError(f"pass {p}: unexpected residual tensors")

    # Row and plane strides are 4160 and 307840 bytes. Each pixel has 16
    # half channels. The two lanes for a pixel own the even and odd channels.
    lines = [
        "    device half *skipData = reinterpret_cast<device half*>(scratch);",
        f"    const uint2 skipExtent = constants[{slot}u].xy;",
        "    const uint skipX = gid.x * 32u + (waveLane & 15u);",
        "    const uint skipBase = (gid.z & 268435455u) * 153920u + (gid.y + 1u) * 2080u",
        "                        + (skipX + 1u) * 16u + (waveLane >> 4u);",
        f"    device const half *skipIn = skipData + {read // 2}u + skipBase;",
        f"    device half *skipOut = skipData + {write // 2}u + skipBase;",
    ]
    for tile in range(2):
        lines.append(f"    const bool valid{tile} = skipX + {tile * 16}u < skipExtent.x && gid.y < skipExtent.y;")
        for channel in range(8):
            slot = tile * 8 + channel
            offset = tile * 256 + channel * 2
            value = f"skipSum{slot}"
            # Add in FP32 before applying the ordered comparison. Keep the
            # pinned half -> float -> half round trip on the store as well.
            lines.append(f"    const float {value} = float(skipIn[{offset}u]) + as_type<float>(local_10[{slot}u]);")
            lines.append(f"    skipOut[{offset}u] = half(float(half(valid{tile} ? "
                         f"({value} > 0.0f ? {value} : {value} * as_type<float>(0x3e4ccccdu)) : 0.0f)));")
    return head + "\n".join(lines + ["}", ""])
