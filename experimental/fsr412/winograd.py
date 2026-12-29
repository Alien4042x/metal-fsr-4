"""Exact F(2x2, 3x3) for the signed 16-channel Lite convolution."""
from pathlib import Path
import re

# Lavin & Gray, https://arxiv.org/abs/1509.09308, F(2, 3).
# Store 2G so both transforms are integral. The inverse divides by four.
H = ((2, 0, 0), (1, 1, 1), (1, -1, 1), (0, 0, 2))


def transform_weights(weights):
    """Transform [9 taps,16 outputs,16 inputs] and guard every FP32 partial."""
    if len(weights) != 9 * 256 or min(weights) < -128 or max(weights) > 127:
        raise ValueError('expected 16x16 signed 3x3 filter')
    result = []
    for hy in H:
        for hx in H:
            factors = [a*b for a in hy for b in hx]
            result.extend(sum(weights[t*256+c]*v for t,v in enumerate(factors) if v)
                          for c in range(256))
    # |B^T d B| <= 4 * 128. Each inverse output combines a 3x3 subset of
    # transformed taps. Bound all additions by the sum of absolute values.
    sums = [sum(map(abs, result[i:i+16])) for i in range(0,len(result),16)]
    bound = max(512*sum(sums[(p+4*y+x)*16+n] for y in range(3) for x in range(3))
                for p in (0,1,4,5) for n in range(16))
    if max(map(abs,result)) > 2048 or bound >= 2**24:
        raise ValueError('Winograd transform would exceed exact integer range')
    return result, bound


def specialize(template, enabled):
    """Select the spatial implementation while preserving baseline shader hashes."""
    def choose(m):
        return m[1] if enabled else (m[2] or '')
    shader = re.sub(r'^#if WINOGRAD\n(.*?)(?:^#else\n(.*?))?^#endif\n', choose,
                    template, flags=re.MULTILINE | re.DOTALL)
    if enabled:
        shader = shader.replace('@WINOGRAD@', Path(__file__).with_suffix('.metal').read_text())
    if '#if WINOGRAD' in shader or '@WINOGRAD@' in shader:
        raise ValueError('incomplete Winograd template')
    return shader
