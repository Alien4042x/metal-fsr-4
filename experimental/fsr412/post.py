"""Repack the inline INT8 postpass parameters for Apple 8x8 SIMD matrices."""
import re
import struct
from pathlib import Path

from lite import need, digest
from winograd import specialize, transform_weights

SOURCES={
    '428fcc358760a46a':'922351ffd81de0161666e8a0d72b676b6cb0d94db3a9a99cf572e5921110de62',
    'd8a918e7384f9cbf':'d11b0374da75a805923aec5aa412fc0de55797d4595862cd6991aacd9fb4e062',
}


def signed(words):
    return list(struct.unpack(f'<{len(words)*4}b',struct.pack(f'<{len(words)}I',*map(int,words))))


def dense(lines,n):
    weights,bias=[],[]
    for line in lines:
        words=re.findall(r'as_type<char4>\((\d+)u\)',line)
        b=re.findall(r'\)\)\) \+ \(?(-?\d+)\)',line)
        need(len(words)==n and len(b)==4,'post: dense constants changed')
        for i in range(0,n,n//4):
            weights+=signed(words[i:i+n//4][::-1])
        bias+=list(map(int,b))
    return weights,bias


def pack(values,k,n):
    # Source [out,in]. Emit a sequence of KxN fragments in Metal lane order.
    need(len(values)==n*k and n%8==k%8==0,'post: bad matrix')
    packed=[]
    for j in range(0,k,8):
        for i in range(0,n,8):
            for lane in range(32):
                row=(lane//16)*4+(lane//2)%4
                col=lane%2*2+(lane//8)%2*4
                for d in range(2):
                    packed.append(values[(i+col+d)*k+j+row])
    return packed


def constants(name,values,bias=False):
    need(len(values)%2==0,'post: odd weights')
    typ='float2' if bias else 'half2'
    values=','.join(f'{typ}({a},{b})' for a,b in zip(values[::2],values[1::2]))
    return f'constant {typ} {name}[]={{'+values+'};\n'


def transform(source,key,*,winograd=False):
    need(digest(source.encode())==SOURCES[key],'post: unverified MSL')
    lines=source.splitlines()
    def line(i):return lines[i-1]
    def block(i,j):return '\n'.join(lines[i-1:j])+'\n'
    def numbers(i):return list(map(int,re.findall(r'-?\d+',line(i).split('= int4(')[1])))
    conv=signed(re.findall(r'(\d+)u',line(81)))
    head=signed(re.findall(r'(\d+)u',line(82)))
    bias=[int(line(i).split(' = ')[1][:-1]) for i in range(112,128)]
    expand,eb=dense(lines[251:273:3],16)
    project,pb=dense(lines[280:290:3],32)
    hb=numbers(368)+numbers(313)
    need(len(conv)==2304 and len(head)==512 and len(hb)==8,'post: unexpected shape')
    if winograd:conv,_=transform_weights(conv)
    table=constants('convW',sum((pack(conv[t:t+256],16,16) for t in range(0,len(conv),256)),[]))
    for name,w,b,k,n in [('expand',expand,eb,16,32),('project',project,pb,32,16),
                          ('head',head,hb*4,16,32)]:
        table+=constants(name+'W',pack(w,k,n))
        table+=constants(name+'B',b,True)
    table+=constants('convB',bias,True)
    ultra=key.startswith('d8')
    shader=specialize(Path(__file__).with_name('post.metal').read_text(),winograd)
    header=block(1,80)+'#include <metal_simdgroup_matrix>\n'+table
    header+=f'constant float convScale=1.f/{128 if ultra else 256}.f;\n'
    header+=f'constant float projectScale=1.f/{128 if ultra else 64}.f;\n'
    kernel=line(85).removesuffix(')')+', uint lane [[thread_index_in_simdgroup]], uint simd [[simdgroup_index_in_threadgroup]])'
    # Keep the original exposure, temporal filter, color reconstruction and writes.
    def var(i):return re.search(r'(_\d+)',line(i))[1]
    end=block(420,476).replace(var(420)+' = float4('+var(409)+')',var(420)+' = float4(prediction)')
    end=end.replace(var(309),'pos').replace(var(466)+'['+var(307)+']','historyColor')
    end=end.replace(var(476)+'['+var(307)+']','result')
    need('float4(prediction)' in end and 'result =' in end and 'historyColor =' in end,'post: reconstruction')
    return (header+shader.replace('@KERNEL@',kernel).replace('@EXPOSURE@',block(89,101))
            .replace('@GAIN@',block(293,303)).replace('@FILTER@',end))
