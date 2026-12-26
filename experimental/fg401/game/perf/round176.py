"""Round to saturating E4M3 directly where the graph immediately decodes it."""
from hashlib import sha256
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[4] / '.local/fg401/tail/fast/176.metal'
PIN = '846686418a6a8ed75ee60f58b6c47d28d8df375598b3686addb11eaa224b1702'

# The 2^-9 subnormal step and 3-bit normal significand rounding are the same
# as compact.quantize_e4m3. Keep the IEEE sign, including for negative zero.
ROUND = """static inline uint round_e4m3_bits(float value) {
    uint bits=as_type<uint>(value);
    uint mag=bits & 0x7fffffffu;
    uint normal=min(0x43e00000u,(mag+0x7ffffu+((mag>>20u)&1u))&0xfff00000u);
    float small=as_type<float>(min(mag,0x3c800000u));
    uint sub=as_type<uint>(rint(small*512.f)*(1.f/512.f));
    uint rounded=mag<0x3c800000u ? sub : normal;
    return mag>=0x7f800000u ? as_type<uint>(float(NAN)) : ((bits&0x80000000u)|rounded);
}
"""


def convert(src):
    if sha256(src.encode()).hexdigest()!=PIN:
        raise ValueError('unexpected fast pass 176')
    pattern = r'as_type<uint>\(fg401_decode_fp8\(fg401_encode_fp8\(as_type<float>\((v\d+)\), true\)\)\)'
    dst,n=re.subn(pattern,r'round_e4m3_bits(as_type<float>(\1))',src)
    if n!=120:
        raise ValueError('unexpected round count')
    return dst.replace('kernel void fg401_pass176_native',ROUND+'kernel void fg401_pass176_native')


def generate(folder):
    if folder.resolve()==SOURCE.parent.resolve():
        raise ValueError('use a separate output directory')
    (folder / SOURCE.name).write_text(convert(SOURCE.read_text()))
