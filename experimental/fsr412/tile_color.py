"""Share identical input color transforms across the 16 x 16 reconstruction tile."""
import re
from lite import need


def cache_colors(source):
    # The generator has already checked the source shader against its fingerprint.
    center=re.search(r'float2 (_\d+) = (.*float\(pos.x\), float\(pos.y\).*\.jitter);',source)
    need(center is not None,'missing post coordinates')
    origin=center[2].replace('float(pos.x), float(pos.y)','float2(gl_WorkGroupID.xy*16u)')
    last=r'int2 (_\d+) = (int2\(int\(MLSR_Optimized_Constants.width_lr - 1u\).+?);'
    limit=re.search(last,source)
    need(limit is not None,'missing post bounds')
    anchor=re.search(r'int2 (_\d+) = int2\(rint\('+center[1]+r'\)\);',source)
    need(anchor is not None,'missing post center')
    pattern=(r'precise::max\(log\(float3\(1\.0\) \+ \(\(r_input_color\.read\('
             r'uint2\(uint2\(clamp\(int2\(uint2\((_\d+, _\d+)\)\), int2\(0\), '+limit[1]+
             r'\)\)\), 0u\)\.xyz \* (_\d+)\) \* 150\.0\)\) \* 0\.117399998009204864501953125, float3\(0\.0\)\)')
    taps=list(re.finditer(pattern,source))
    need(len(taps)==9 and len(set(t[2] for t in taps))==1,'unexpected log filter')
    coords=[t[1].split(', ') for t in taps]
    xs,ys=[list(dict.fromkeys(axis)) for axis in zip(*coords)]
    need(len(xs)==len(ys)==3 and coords==[[x,y] for y in ys for x in xs],'unexpected tap order')
    # The four Cube profiles sample at most 2/3 input pixels per output.
    # Even at 3/4 the rounded centers span at most 12 steps, plus a halo.
    tile=f"""
    const int2 firstTap=int2(rint({origin}))-1;
    const int2 lastColor={limit[2]};
    threadgroup float3 logRGB[16*16];
    for(uint q=simd*32+lane;q<16*16;q+=256) {{
        int2 location=clamp(firstTap+int2(q%16,q/16),int2(0),lastColor);
        float3 rgb=r_input_color.read(uint2(location),0u).xyz;
        logRGB[q]=precise::max(log(float3(1.0)+((rgb*{taps[0][2]})*150.0))*0.117399998009204864501953125,float3(0.0));
    }}
    threadgroup_barrier(mem_flags::mem_threadgroup);
    const int2 centerTap=clamp({anchor[1]}-firstTap,int2(1),int2(14));
    const int tileIndex=centerTap.y*16+centerTap.x;
"""
    for i,match in enumerate(taps):
        source=source.replace(match[0],f'logRGB[tileIndex+({(i//3-1)*16+i%3-1})]')
    return source.replace(limit[0],tile)
