"""Verify AMD SDK 2.4.0 assets and translate the Cube INT8 variants, outside the game."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import struct
import subprocess

from sdk240 import NETWORKS, shader

SDK='7539ae8b6568ad29ed78a753404351daf3b5cca7'
CROSS='41c2648c7d1d45b9c97922af2f6ad75e26802c29'
SHA={'vk':'4a7e895af6e0b615d40a84d59eb8c2b1054ad91cdd0c739567940270d51bdab7',
     'dx12':'aad4fccccb29084a655f9a4f9f613bd22c8c03fb4a0f8840148cc6543b4ccace'}
BASE=Path(__file__).resolve().parents[2]/'.local/fsr412'
DISPLAY=(3440,1440)
ASSET_SOURCE='sdk240-pe-layout'


def need(condition,message):
    if not condition: raise ValueError(message)


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def load(folder):
    files={'vk':'amd_fidelityfx_upscaler_vk.dll','dx12':'amd_fidelityfx_upscaler_dx12.dll'}
    data={name:(folder/path).read_bytes() for name,path in files.items()}
    for key,b in data.items(): need(digest(b)==SHA[key],'wrong input '+key)
    return data['vk'],data['dx12']


def known_graph(graph):
    if graph.get('sdk')!=SDK or graph.get('cross')!=CROSS:
        return False
    if graph.get('asset_source')==ASSET_SOURCE:
        return graph.get('sha256')==SHA
    # Keep old timing and parity reports verifiable against their original manifest.
    legacy_sha=dict(SHA,mapping='0c7b678814148208a9e638bc6ac255618eff475ebaa6d812f2ff8ab01ca4f12f')
    return (graph.get('asset_source') is None and graph.get('sha256')==legacy_sha
            and graph.get('mapping')=='bef010431d775de1d07e1145d387798ecf84c47b')


def inspect_spv(blob):
    need(len(blob)>=20 and len(blob)%4==0,'bad module size')
    words=struct.unpack('<%dI'%(len(blob)//4),blob)
    need(words[0]==0x07230203,'wrong SPIR-V magic')
    pos=5
    dots=0
    entries=[]
    local=[]
    while pos<len(words):
        op=words[pos]&65535
        n=words[pos]>>16
        need(0<n<=len(words)-pos,'truncated instruction')
        if op==15:
            need(n>=5 and words[pos+1]==5,'expected compute')
            entries.append(blob[4*(pos+3):4*(pos+n)].split(b'\0')[0].decode('ascii'))
        if op==16 and n==6 and words[pos+2]==17:local.append(words[pos+3:pos+6])
        if op==4450:dots+=1
        pos+=n
    need(len(entries)==len(local)==1 and min(local[0])>0,'missing entry or local size')
    return dict(entry=entries[0],local=list(local[0]),sdot_instructions=dots,sha256=digest(blob))


def initializer(vk,dx,start,size):
    need(start>=0 and size>0 and start+size<=len(vk),'invalid initializer')
    b=vk[start:start+size]
    need(dx.count(b)==vk.count(b)>0,'initializer mismatch')
    return b


def launch(net,modules,preset,out):
    """Resolve the 2160 bucket's launch sizes and check the probe's binding contract."""
    plan=net[preset]
    need(len(plan['order'])==10 and len(net['shifts'])==9,'unsupported Lite schedule')
    width,height=DISPLAY
    sizes=[[width>>s,height>>s] for s in net['shifts']]
    dispatch=[]
    for i,(key,rule) in enumerate(zip(plan['order'],plan['groups'],strict=True)):
        text=(out/(key+'.metal')).read_text()
        signature=next(line for line in text.splitlines() if line.startswith('kernel void '))
        bindings=re.findall(r'(\w+) \[\[(buffer|texture|sampler)\((\d+)\)\]\]',signature)
        buf=['ScratchBuffer']
        tex=[]
        smp=[]
        if i in (0,2,5,7):buf.append('InitializerBuffer')
        if i in (0,9):buf.append('MLSR_Optimized_Constants')
        elif i!=2:buf.append('CsTensorSizes')
        if i==0:
            tex='r_history_color r_velocity r_depth r_input_color r_recurrent_0 r_input_exposure r_auto_exposure_texture rw_reprojected_color'.split()
            smp=['g_history_sampler']
        if i==9:
            tex='r_input_color r_input_exposure r_reprojected_color rw_history_color rw_mlsr_output_color rw_recurrent_0 rw_auto_exposure_texture'.split()
        expected=[(n,t,str(j)) for t,lst in (('buffer',buf),('texture',tex),('sampler',smp)) for j,n in enumerate(lst)]
        need(bindings==expected,'unexpected MSL layout '+key)
        need((rule=='post')==(i in (1,3,4,6,8)),'unexpected border pass')
        if rule=='post':
            # Each thread clears one padding element. Read caps from the actual shader.
            m=re.findall(r'min\(\(uint2\((\d+)u, (\d+)u\) - CsTensorSizes.tensorSizes\[(\d+)\].xy\), uint2\((\d+)u, (\d+)u\)\)',text)
            need(len(m)==1,'unrecognised tensor border '+key)
            bx,by,index,cx,cy=map(int,m[0])
            w,h=sizes[index]
            need(bx>w and by>h and modules[key]['local']==[32,1,1],'invalid border')
            dx,dy=min(bx-w,cx),min(by-h,cy)
            elements=(1+w+dx)*(1+dy)+h*(1+dx)
            dispatch.append([(elements+31)//32,1])
        else:
            shift,x,y=rule
            need(shift==0 and min(x,y)>0,'unexpected grid')
            dispatch.append([(width+x-1)//x,(height+y-1)//y])
    return dispatch


DOT=re.compile(r'reduce_add\(int4\((as_type<char4>\(.*?\))\) \* int4\((as_type<char4>\(.*?\))\)\) (?=\+)')


def specialize(source,meta):
    # Each signed 8-bit product fits a signed 16-bit lane. Widen *before*
    # reduction, as the four products together can reach 65536.
    code,count=DOT.subn(r'reduce_add(int4(short4(\1) * short4(\2))) ',source)
    need(count==meta['sdot_instructions'],'unexpected signed dot lowering')
    if 'gl_WorkGroupID.z' in code:
        need(meta['entry'].endswith('_pass3') and meta['local'][2]==1,'unexpected z axis')
        # All probe dispatches use exactly one threadgroup in z.
        code=code.replace('gl_WorkGroupID.z','0u')
    return code


def build(folder,out,cross,optimized=False):
    vk,dx=load(folder)
    info=dict(sdk=SDK,asset_source=ASSET_SOURCE,cross=CROSS,sha256=SHA,networks={},
              lowering='short' if optimized else 'direct')
    found={}
    initial={}
    for name,net in NETWORKS.items():
        need(all(net['id'].encode()+b'\0' in b for b in (vk,dx)),'unknown provider')
        rec=info['networks'][name]=dict(id=net['id'],shifts=net['shifts'])
        for preset in ('standard','ultra'):
            weight_offset,offsets=net[preset]
            need(len(offsets)==len(net['groups']),'incomplete schedule')
            order=[]
            for offset in offsets:
                blob=shader(vk,offset)
                key=digest(blob)[:16]
                previous=found.setdefault(key,blob)
                need(previous==blob,'ambiguous shader identifier')
                order.append(key)
            data=initializer(vk,dx,weight_offset,net['initializer_bytes'])
            rec[preset]=dict(initializer_bytes=len(data),initializer_sha256=digest(data),
                             scratch=net['scratch'],order=order,groups=net['groups'])
            if name=='lite':initial[preset]=data
    info['modules']={k:inspect_spv(b) for k,b in sorted(found.items())}
    out.mkdir()
    for preset,data in initial.items():(out/(preset+'.bin')).write_bytes(data)
    for key in sorted({k for p in initial for k in info['networks']['lite'][p]['order']}):
        f=out/(key+'.spv')
        f.write_bytes(found[key])
        result=subprocess.run([cross,str(f),'--msl','--msl-version','31000'],capture_output=True,timeout=30)
        need(result.returncode==0 and b'kernel void ' in result.stdout,
             key+' translation failed '+result.stderr.decode(errors='replace')[:320])
        meta=info['modules'][key]
        source=specialize(result.stdout.decode(),meta).encode() if optimized else result.stdout
        (out/(key+'.metal')).write_bytes(source)
        meta['msl_sha256']=digest(source)
    net=info['networks']['lite']
    net['display']=DISPLAY
    for preset in initial:net[preset]['dispatch']=launch(net,info['modules'],preset,out)
    (out/'graph.json').write_text(json.dumps(info,indent=2)+'\n')
    return info


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs',type=Path,default=BASE)
    parser.add_argument('--cross',type=Path,default=BASE/'spirv-cross')
    parser.add_argument('--out',type=Path)
    parser.add_argument('--optimize',action='store_true')
    a=parser.parse_args()
    target=a.out or BASE/('short' if a.optimize else 'direct')
    report=build(a.inputs,target,a.cross,a.optimize)
    print('Verified modules:',len(report['modules']),'translated:',sum('msl_sha256' in s for s in report['modules'].values()))
