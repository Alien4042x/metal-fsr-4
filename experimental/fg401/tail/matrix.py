"""Specialize the pinned 16x16 matrix sites for direct 8x8 SIMD-group loads."""
from collections import Counter
import hashlib
import re
import even
from early import even as early
from front import body, join
from middle import body as mid_body, join as mid_join
from probe import OUT, need, checked
from stem import input as stem_input, body as stem_body

PINS={**stem_input.PINS,**stem_body.PINS,**body.PINS,**join.PINS,**early.PINS,**mid_body.PINS,**mid_join.PINS,**even.PINS}
TILES=((0,0),(0,8),(8,0),(8,8))
SOURCE=re.compile(r'(initializer|scratch)\[\(\(\((v?\d+) \+ \(\(waveLane \+ 0u\) (?:>> 4|& 15u)\) \* (\d+) ')
ASSIGN=re.compile(r'\s*(v\d+) = (.*);')
BARRIER='simdgroup_barrier(mem_flags::mem_threadgroup);'


def operand(lines, defs, is_b):
    """Match every address and shift from the original lane loads, including transpose."""
    letter,buffer=('B','scratch') if is_b else ('A','initializer')
    major,minor=('& 15u','>> 4') if is_b else ('>> 4','& 15u')
    for slot,line in enumerate(lines):
        idx=even.TailGenerator.packed_row_major(slot)
        prefix=f'mma{letter}[{idx}] = half(as_type<float>('
        need(line.startswith(prefix) and line.endswith('));'),'wrong matrix lane layout')
        reg=line[len(prefix):-3]
        expr=defs.get(reg,'')
        if not slot:
            m=SOURCE.search(expr)
            if not m:return None  # Computed input, keep the original staging.
            need(m[1]==buffer,'wrong binding')
            base,stride=m[2],int(m[3])
            fp8='fg401_decode_fp8' in expr
            if fp8 and is_b:return None  # Dynamic E4M3 activations.
            size=1 if fp8 else 2
            need(stride>=16*size and stride%size==0,'wrong matrix stride')
        lane=f'(waveLane + {slot*32}u)'
        address=f'(({base} + ({lane} {major}) * {stride} + ({lane} {minor}) * {size}u))'
        word=f'({buffer}[({address} & ~3u) >> 2] >> ({address} & {4-size}u) * 8u)'
        expected=(f'as_type<uint>(fg401_decode_fp8({word} & 0xffu))' if fp8 else
                  f'as_type<uint>(float(as_type<half>(ushort({word} & 0xffffu))))')
        need(expr==expected,'unexpected operand '+reg)
    ptr=(f'decoded + {base}' if fp8 else
         f'reinterpret_cast<device const half*>({buffer}) + ({base} >> 1)')
    return ptr,stride//size


def tiles(a,b):
    # Load both rows and columns just once per K, with four FP32 accumulators.
    yield '{'
    for r,c in TILES:
        yield f'    simdgroup_float8x8 c{r}{c};'
        yield f'    simdgroup_load(c{r}{c}, mmaC + {r*16+c}, 16);'
    yield '    for (uint k=0; k<16; k+=8) {'
    yield '        simdgroup_half8x8 a0, a8, b0, b8;'
    pa,sa=a or ('mmaA',16)
    for i in (0,8):
        yield f'        simdgroup_load(a{i}, {pa} + {i*sa}u + k, {sa});'
        if b:
            pb,sb=b
            yield f'        simdgroup_load(b{i}, {pb} + {i*sb}u + k, {sb}, ulong2(0), true);'
        else:
            yield f'        simdgroup_load(b{i}, mmaB + k*16u + {i}u, 16);'
    for r,c in TILES:
        yield f'        simdgroup_multiply_accumulate(c{r}{c}, a{r}, b{c}, c{r}{c});'
    yield '    }'
    for r,c in TILES:
        yield f'    simdgroup_store(c{r}{c}, mmaResult + {r*16+c}, 16);'
    yield '}'


def narrow_stores(src):
    """Write the actual byte or half channel instead of a CAS on its enclosing word."""
    definitions=dict(re.findall(r'(v\d+) = as_type<uint>\(fg401_decode_fp8\(fg401_encode_fp8\(as_type<float>\((v\d+)\), true\)\)\);',src))
    lines=src.splitlines()
    replaced=0
    for i,line in enumerate(lines):
        if not line.strip().startswith('uint storeMask'):continue
        tag,mask,shift=re.fullmatch(r'        uint storeMask(\d+_\d+) = (0xffffu|0xffu) << (.*);',line).groups()
        size=1 if mask=='0xffu' else 2
        addr=re.fullmatch(r'\((.*) & '+str(4-size)+r'u\) \* 8u',shift)[1]
        word=f'(({addr} & ~3u) >> 2)'
        need(f'scratchAtomic + {word},' in lines[i+1] and f'scratchAtomic + {word},' in lines[i+5],
             'wrong atomic word')
        packed=lines[i+4].split(' | ((',1)[1].split(' << ',1)[0]
        need(lines[i+4].endswith(f' << {shift}) & storeMask{tag});'),'wrong atomic mask')
        if size==1:
            reg=re.fullmatch(r'fg401_encode_fp8\(as_type<float>\((v\d+)\), false\)',packed)[1]
            if reg in definitions:
                # The only non-identity E4M3 round trip is negative NaN.
                packed=f'fg401_canonical(fg401_encode_fp8(as_type<float>({definitions[reg]}), true))'
        # The AGS store maps one lane/slot to one tensor element.
        # Distinct byte addresses remain distinct even inside one 32-bit word.
        typ='uchar' if size==1 else 'ushort'
        lines[i]=f'        reinterpret_cast<device {typ}*>(scratch)[{addr} / {size}u] = {typ}({packed});'
        lines[i+1:i+6]=['']*5
        replaced+=1
    need(replaced==src.count('atomic_compare_exchange_weak_explicit('),'unrecognized channel store')
    return '\n'.join(x for x in lines if x and 'device atomic_uint *scratchAtomic =' not in x)+'\n'


def fast_fp8(src):
    """E4M3 subnormals have a uniform spacing of 2^-9. Round once, ties to even."""
    if 'fg401_encode_fp8(' not in src:return src
    start=src.index('    uint shift = clamp(141u')
    end=src.index('    uint packed = exponent',start)
    src=src[:start]+'''    float small = as_type<float>(min(magnitude, 0x3c800000u));
    uint subnormal = uint(rint(small * 512.0f));
'''+src[end:]
    src=src.replace('    uint mantissa = magnitude & 0x7fffffu;\n','')
    return src.replace('static inline uint fg401_encode_fp8(',
        'static inline uint fg401_canonical(uint bits) { return bits==255u ? 127u : bits; }\n'
        'static inline uint fg401_encode_fp8(')


def convert(p,src):
    need(hashlib.sha256(src.encode()).hexdigest()==PINS[p][2],f'unknown PSO {p} source')
    lines=src.splitlines()
    defs={m[1]:m[2] for line in lines if (m:=ASSIGN.fullmatch(line))}
    counts=Counter()
    for i,line in enumerate(lines):
        if 'for (uint matrixRow' not in line:continue
        need(lines[i-1].strip()==lines[i+13].strip()==BARRIER,'wrong barriers')
        stage=[x.strip() for x in lines[i-25:i-1]]
        a=operand(stage[0::3],defs,False)
        b=operand(stage[1::3],defs,True)
        counts['mma']+=1
        counts['A']+=bool(a)
        counts['B']+=bool(b)
        for j in range(8):
            if a:lines[i-25+3*j]=''
            if b:lines[i-24+3*j]=''
        # The dead scalar SSA loads have no side effects and are pruned by Metal.
        indent=line[:len(line)-len(line.lstrip())]
        lines[i]='\n'.join(indent+s for s in tiles(a,b))
        lines[i+1:i+13]=['']*12
    need(counts['A']>0 and counts['mma']==src.count('simdgroup_multiply_accumulate('),'incomplete specialization')
    result='\n'.join(x for x in lines if x)+'\n'
    if 'decoded +' in result:
        anchor='    device uint *scratch [[buffer(0)]],'
        need(result.count(anchor)==1,'missing scratch binding')
        result=result.replace(anchor,anchor+'\n    device const half *decoded [[buffer(3)]],')
    return fast_fp8(narrow_stores(result)),counts


def generate(folder,verify=False,include_middle=True,include_stem=True):
    dest=folder/'matrix'
    if not verify:dest.mkdir(exist_ok=True)
    total=Counter()
    for p in sorted(PINS):
        if not include_stem and p<57:continue
        if not include_middle and 107<=p<=148:continue
        base=folder if p>=154 else folder.parent/('stem' if p<57 else 'front' if p<91 else 'early' if p<=106 else 'middle')
        result,counts=convert(p,(base/'loops'/f'{p}.metal').read_text())
        total.update(counts)
        file=dest/f'{p}.metal'
        if not verify:file.write_text(result)
        checked(file,hashlib.sha256(result.encode()).hexdigest())
    return total

if __name__=='__main__':print(generate(OUT/'tail'))
