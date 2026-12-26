#!/usr/bin/env python3
"""Experimental AGS-to-standard-DXIL lowering for 16x16 matrices, wave32.
All virtual matrix registers contain one F32 value per lane per slot.
No capability advertising; unsupported types/operators fail closed.
"""
import argparse,json,re,os
from pathlib import Path
from inspect_ags import inspect

class Emitter:
 def __init__(self):self.n=0;self.lines=[]
 def emit(self,expr):
  self.n+=1;v=f'%wm{self.n}';self.lines.append(f'  {v} = {expr}');return v
 def op(self,op,a,b,ty='i32'):return self.emit(f'{op} {ty} {a}, {b}')
 def bitfloat(self,x):return self.emit(f'bitcast i32 {x} to float')
 def bits(self,x):return self.emit(f'bitcast float {x} to i32')
 def tree_select(self,values,k):
  # K runs from 0 to 15. Select B[K >> 1] without a seven-select dependency
  # chain. No change to the sequence of FP32 products or additions.
  for bit in (2,4,8):
   test=self.emit(f'icmp ne i32 {self.op("and",k,bit)}, 0')
   values=[self.emit(f'select i1 {test}, float {odd}, float {even}')
           for even,odd in zip(values[::2],values[1::2])]
  return values[0]
 def fp8(self,b):
  sign=self.op('shl',self.op('and',b,128),24);exp=self.op('and',self.op('lshr',b,3),15);mant=self.op('and',b,7)
  normal=self.bitfloat(self.op('or',sign,self.op('or',self.op('shl',self.op('add',exp,120),23),self.op('shl',mant,20))))
  sub=self.op('fmul',self.emit(f'uitofp i32 {mant} to float'),'1.953125e-03','float')
  sub=self.bitfloat(self.op('or',sign,self.bits(sub)));iszero=self.emit(f'icmp eq i32 {exp}, 0')
  value=self.emit(f'select i1 {iszero}, float {sub}, float {normal}')
  isnan=self.emit(f'icmp eq i32 {self.op("and",b,127)}, 127')
  return self.emit(f'select i1 {isnan}, float 0x7FF8000000000000, float {value}')
 def half_rne(self,value):
  b=self.bits(value);sign=self.op('and',self.op('lshr',b,16),32768);mag=self.op('and',b,2147483647)
  exp=self.op('and',self.op('lshr',mag,23),255);mant=self.op('and',mag,8388607)
  # Normal values: bias plus tie-to-even correction before removing 13 bits.
  rounded=self.op('add',mag,self.op('add',4095,self.op('and',self.op('lshr',mag,13),1)))
  normal=self.op('sub',self.op('lshr',rounded,13),114688)
  overflow=self.emit(f'icmp uge i32 {normal}, 31744')
  normal=self.emit(f'select i1 {overflow}, i32 31744, i32 {normal}')
  # Subnormal shift is clamped even in inactive select arms (avoid LLVM poison).
  shift=self.op('sub',126,exp);high=self.emit(f'icmp ugt i32 {shift}, 24')
  shift=self.emit(f'select i1 {high}, i32 24, i32 {shift}')
  low=self.emit(f'icmp ult i32 {shift}, 1');shift=self.emit(f'select i1 {low}, i32 1, i32 {shift}')
  sig=self.op('or',mant,8388608);q=self.op('lshr',sig,shift)
  mask=self.op('sub',self.op('shl',1,shift),1);rem=self.op('and',sig,mask)
  half=self.op('shl',1,self.op('sub',shift,1));gt=self.emit(f'icmp ugt i32 {rem}, {half}');eq=self.emit(f'icmp eq i32 {rem}, {half}')
  odd=self.emit(f'icmp ne i32 {self.op("and",q,1)}, 0');inc=self.op('or',gt,self.op('and',eq,odd,'i1'),'i1')
  sub=self.op('add',q,self.emit(f'zext i1 {inc} to i32'));tiny=self.emit(f'icmp ult i32 {exp}, 102')
  sub=self.emit(f'select i1 {tiny}, i32 0, i32 {sub}');isnormal=self.emit(f'icmp uge i32 {exp}, 113')
  packed=self.emit(f'select i1 {isnormal}, i32 {normal}, i32 {sub}')
  nan=self.emit(f'icmp ugt i32 {mag}, 2139095040');packed=self.emit(f'select i1 {nan}, i32 32256, i32 {packed}')
  return self.op('or',sign,packed)
 def fp8_rne(self,value,saturating):
  b=self.bits(value);sign=self.op('and',self.op('lshr',b,24),128);mag=self.op('and',b,2147483647)
  exp=self.op('and',self.op('lshr',mag,23),255);mant=self.op('and',mag,8388607)
  # Normal values: bias plus tie-to-even correction before removing 20 bits.
  rounded=self.op('add',mag,self.op('add',524287,self.op('and',self.op('lshr',mag,20),1)))
  normal=self.op('sub',self.op('lshr',rounded,20),960)
  overflow=self.emit(f'icmp ugt i32 {normal}, 126')
  normal=self.emit(f'select i1 {overflow}, i32 {126 if saturating else 127}, i32 {normal}')
  # Subnormal shift is clamped even in inactive select arms (avoid LLVM poison).
  shift=self.op('sub',141,exp);high=self.emit(f'icmp ugt i32 {shift}, 24')
  shift=self.emit(f'select i1 {high}, i32 24, i32 {shift}')
  low=self.emit(f'icmp ult i32 {shift}, 1');shift=self.emit(f'select i1 {low}, i32 1, i32 {shift}')
  sig=self.op('or',mant,8388608);q=self.op('lshr',sig,shift)
  mask=self.op('sub',self.op('shl',1,shift),1);rem=self.op('and',sig,mask)
  half=self.op('shl',1,self.op('sub',shift,1));gt=self.emit(f'icmp ugt i32 {rem}, {half}');eq=self.emit(f'icmp eq i32 {rem}, {half}')
  odd=self.emit(f'icmp ne i32 {self.op("and",q,1)}, 0');inc=self.op('or',gt,self.op('and',eq,odd,'i1'),'i1')
  sub=self.op('add',q,self.emit(f'zext i1 {inc} to i32'));tiny=self.emit(f'icmp ult i32 {exp}, 117')
  sub=self.emit(f'select i1 {tiny}, i32 0, i32 {sub}');isnormal=self.emit(f'icmp uge i32 {exp}, 121')
  packed=self.emit(f'select i1 {isnormal}, i32 {normal}, i32 {sub}')
  nan=self.emit(f'icmp uge i32 {mag}, 2139095040');packed=self.emit(f'select i1 {nan}, i32 127, i32 {packed}')
  return self.op('or',sign,packed)
 def address(self,slot,lane,code,offset,stride):
  fmt=code&15
  if code&~0xff or ((code>>4)&7)>2 or fmt not in [4,6,10]:raise ValueError(f'unsupported type {code:#x}')
  idx=self.op('add',lane,slot*32);row=self.op('lshr',idx,4);col=self.op('and',idx,15)
  if code&128:row,col=col,row
  return self.op('add',offset,self.op('add',self.op('mul',row,stride),self.op('mul',col,{4:2,6:4,10:1}[fmt])))
 def lds_pointer(self,g,address):
  index=self.op('lshr',address,2)
  return self.emit(f'getelementptr {g["lds_type"]}, {g["lds_type"]} addrspace(3)* {g["lds_global"]}, i32 0, i32 {index}')
 def load(self,handle,address,fmt):
  wordaddr=self.op('and',address,-4)
  if isinstance(handle,dict):
   ptr=self.lds_pointer(handle,address);value=self.emit(f'load i32, i32 addrspace(3)* {ptr}, align 4')
  else:
   word=self.emit(f'call %dx.types.ResRet.i32 @dx.op.rawBufferLoad.i32(i32 139, %dx.types.Handle {handle}, i32 {wordaddr}, i32 undef, i8 1, i32 4)')
   value=self.emit(f'extractvalue %dx.types.ResRet.i32 {word}, 0')
  if fmt==6:return value
  shift=self.op('mul',self.op('and',address,3),8);value=self.op('lshr',value,shift)
  if fmt==10:return self.bits(self.fp8(self.op('and',value,255)))
  return self.bits(self.emit(f'call float @dx.op.legacyF16ToF32(i32 131, i32 {self.op("and",value,65535)})'))
 def transposed_load(self,handle,base,fmt):
  # For one lane in a transposed tile the byte addresses are base + j*4
  # (half) or base + j*2 (E4M3). Read only words the scalar path accesses.
  word=self.op('and',base,-4)
  def block(addr,mask):
   buf=self.emit(f'call %dx.types.ResRet.i32 @dx.op.rawBufferLoad.i32(i32 139, %dx.types.Handle {handle}, i32 {addr}, i32 undef, i8 {mask}, i32 4)')
   return [self.emit(f'extractvalue %dx.types.ResRet.i32 {buf}, {i}') for i in range(4 if mask==15 else 1)]
  first=block(word,15)
  shift=self.op('mul',self.op('and',base,3),8)
  if fmt==4:
   second=block(self.op('add',word,16),15)
   halfs=[self.op('and',self.op('lshr',v,shift),65535) for v in first+second]
   return [self.bits(self.emit(f'call float @dx.op.legacyF16ToF32(i32 131, i32 {v})')) for v in halfs]
  if fmt!=10:raise ValueError('unsupported vector format')
  # The eighth byte can fall in a fifth word. Use its exact address even
  # when that duplicates the fourth word, avoiding a speculative overread.
  last=block(self.op('and',self.op('add',base,14),-4),1)[0]
  high=self.emit(f'icmp uge i32 {shift}, 16')
  odd_shift=self.op('xor',shift,16)
  values=[]
  for j,v in enumerate(first):
   odd=last if j==3 else self.emit(f'select i1 {high}, i32 {first[j+1]}, i32 {v}')
   for data,s in ((v,shift),(odd,odd_shift)):
    values.append(self.bits(self.fp8(self.op('and',self.op('lshr',data,s),255))))
  return values

def lower(text):
 report=inspect(text)
 if report['errors'] or not report['sequences']:raise ValueError(report['errors'] or 'no AGS sequences')
 if not re.search(r'NumThreads=\(32,1,[124]\)',text):raise ValueError('only one full wave32 per group supported')
 lines=text.rstrip('\0').splitlines();edits={};e=Emitter();removed=0
 block='0';line_blocks={};tails={};definitions={}
 for no,line in enumerate(lines,1):
  match=re.match(r'(?:; <label>:|^)([0-9]+):?',line)
  if match:block=match[1]
  line_blocks[no]=block
  definition=re.match(r'\s*(%\w+) = ',line)
  if definition:definitions[definition[1]]=no
 loop_mode=os.environ.get('WMMA_LOOP_MATMUL')=='1'
 mad_mode=os.environ.get('WMMA_MAD_MATMUL')=='1'
 pair_k=os.environ.get('WMMA_PAIR_K')=='1'
 tree=os.environ.get('WMMA_TREE_SELECT')=='1'
 vector=os.environ.get('WMMA_VECTOR_LOAD')=='1'
 if tree and (pair_k or mad_mode or not loop_mode):raise ValueError('tree requires standard loop arithmetic')
 if pair_k and (mad_mode or not loop_mode):raise ValueError('paired K requires standard loop arithmetic')
 loop_metadata=max(map(int,re.findall(r'^!(\d+) =',text,re.M)))+1
 for g in report['sequences']:
  calls=g['calls'];op=g['operation'].replace('lds_','');islds=g['operation'].startswith('lds_');config=next((c for c in calls if c['phase']==1),calls[0])
  at=config['line'];outputs=[];e.lines=[]
  lane=e.emit('call i32 @dx.op.waveGetLaneIndex(i32 111)')
  if op in ('load','store'):
   handle=g if islds else g['resource_handle']
   offset=e.op('mul',g['offset'],4) if islds else g['offset']
   stride=e.op('mul',g['stride'],4) if islds else g['stride']
   if islds:
    edits[definitions[g['lds_hook']]]=''
   code=g['type_code'];fmt=code&15
   hook=(calls[1] if op=='load' else calls[-1])['arg0']
   # Remove the dummy memory access used to encode the binding, preserve SSA.
   no=definitions.get(hook)
   if no and ' = extractvalue' in lines[no-1]:
    raw=re.search(r'extractvalue %dx.types.ResRet.i32 (%\w+)',lines[no-1])[1]
    edits[definitions[raw]]=''
    edits[no]=''
   if op=='load':
    if vector and not islds and code&128 and fmt in (4,10):
     outputs=e.transposed_load(handle,e.address(0,lane,code,offset,stride),fmt)
    else:
     for j in range(8):outputs.append(e.load(handle,e.address(j,lane,code,offset,stride),fmt))
   else:
    if islds and fmt!=6:raise ValueError('LDS stores currently F32 only')
    if fmt not in (4,6,10):raise ValueError('unsupported store format')
    at=calls[-1]['line'];inputs=[c[a] for c in calls[1:-1] for a in ('arg0','arg1')]
    for j,v in enumerate(inputs):
     address=e.address(j,lane,code,offset,stride)
     if islds and fmt==6:
      ptr=e.lds_pointer(handle,address);e.lines.append(f'  store i32 {v}, i32 addrspace(3)* {ptr}, align 4')
     elif fmt==6:
      e.lines.append(f'  call void @dx.op.rawBufferStore.i32(i32 140, %dx.types.Handle {g["resource_handle"]}, i32 {address}, i32 undef, i32 {v}, i32 undef, i32 undef, i32 undef, i8 1, i32 4)')
     else:
      value=e.bitfloat(v);packed=e.half_rne(value) if fmt==4 else e.fp8_rne(value,False)
      shift=e.op('mul',e.op('and',address,2 if fmt==4 else 3),8);word=e.op('and',address,-4)
      mask=e.op('xor',e.op('shl',65535 if fmt==4 else 255,shift),-1);data=e.op('shl',packed,shift)
      # Each halfword is independently masked, preserving concurrent neighbour writes.
      e.emit(f'call i32 @dx.op.atomicBinOp.i32(i32 78, %dx.types.Handle {g["resource_handle"]}, i32 1, i32 {word}, i32 undef, i32 undef, i32 {mask})')
      e.emit(f'call i32 @dx.op.atomicBinOp.i32(i32 78, %dx.types.Handle {g["resource_handle"]}, i32 2, i32 {word}, i32 undef, i32 undef, i32 {data})')
  elif op=='matmul':
   if g['matrix_opcode'] not in (5,7):raise ValueError('unsupported matmul mode')
   inputs=[c[a] for c in calls[:12] for a in ('arg0','arg1')];A,B,C=[list(map(e.bitfloat,inputs[i:i+8])) for i in (0,8,16)]
   half=e.op('and',lane,16);col=e.op('and',lane,15)
   if loop_mode:
    # Split only this straight-line AGS sequence. Repair outgoing PHI edges below.
    block=line_blocks[at];previous=tails.get(block,block)
    ident=e.n;loop=f'wmloop{ident}';end=f'wmend{ident}';k=f'%wmk{ident}';kn=f'%wmkn{ident}'
    e.lines.extend([f'  br label %{loop}',loop+':',f'  {k} = phi i32 [0, %{previous}], [{kn}, %{loop}]'])
    for j in range(8):e.lines.append(f'  %wma{ident}_{j} = phi float [{C[j]}, %{previous}], [%wmnext{ident}_{j}, %{loop}]')
    if tree:bv=e.tree_select(B,k)
    else:
     slot=e.op('lshr',k,1);bv=B[0]
     for j in range(1,8):
      cond=e.emit(f'icmp eq i32 {slot}, {j}');bv=e.emit(f'select i1 {cond}, float {B[j]}, float {bv}')
    # B[k/2] serves both halves of a wave. Select the register once per
    # pair and broadcast the even and odd lanes separately. Keep the two
    # FP32 multiply-add steps in the original order, without contraction.
    stride=2 if pair_k else 1
    for step in range(stride):
     bl=e.op('add',col,step*16) if pair_k else e.op('add',col,e.op('shl',e.op('and',k,1),4))
     al=e.op('add',half,k if step==0 else e.op('add',k,1))
     bcast=e.emit(f'call float @dx.op.waveReadLaneAt.f32(i32 117, float {bv}, i32 {bl})')
     for j in range(8):
      av=e.emit(f'call float @dx.op.waveReadLaneAt.f32(i32 117, float {A[j]}, i32 {al})')
      acc=f'%wma{ident}_{j}' if step==0 else f'%wmpair{ident}_{j}'
      out=f'%wmnext{ident}_{j}' if step==stride-1 else f'%wmpair{ident}_{j}'
      if mad_mode:e.lines.append(f'  {out} = call float @dx.op.tertiary.f32(i32 46, float {av}, float {bcast}, float {acc})')
      else:
       product=e.op('fmul',av,bcast,'float');e.lines.append(f'  {out} = fadd float {acc}, {product}')
    e.lines.append(f'  {kn} = add i32 {k}, {stride}');condition=e.emit(f'icmp ult i32 {kn}, 16')
    e.lines.extend([f'  br i1 {condition}, label %{loop}, label %{end}, !llvm.loop !{loop_metadata}',end+':'])
    tails[block]=end
    outputs=[e.bits(f'%wmnext{ident}_{j}') for j in range(8)]
   else:
    a_lanes=[e.op('add',half,k) for k in range(16)];b_values=[]
    for k in range(16):
     bl=e.op('add',col,(k%2)*16)
     b_values.append(e.emit(f'call float @dx.op.waveReadLaneAt.f32(i32 117, float {B[k//2]}, i32 {bl})'))
    for j in range(8):
     acc=C[j]
     for k in range(16):
      av=e.emit(f'call float @dx.op.waveReadLaneAt.f32(i32 117, float {A[j]}, i32 {a_lanes[k]})')
      acc=e.op('fadd',acc,e.op('fmul',av,b_values[k],'float'),'float')
     outputs.append(e.bits(acc))
  elif op=='length':
   code=calls[0]['data']
   if code&~0xff or code&15 not in (4,6,10):raise ValueError('unsupported length type')
   outputs=[str(2 if code&15==10 else 8)]
  elif op in ('copy','element_fill','extract'):
   inputs=[c[a] for c in calls[:4] for a in ('arg0','arg1')]
   code=config['data'];fmt=code&15
   if code&~0xff or fmt not in (4,6,10):raise ValueError('unsupported copy/fill source')
   if op=='copy':
    if not config['arg0'].isdecimal() or config['arg1'] not in ('0','1'):raise ValueError('dynamic copy type')
    target=int(config['arg0']);targetfmt=target&15
    if target&~0xff or targetfmt not in (4,6,10):raise ValueError('unsupported copy destination')
    for value in inputs:
     if targetfmt==4 and fmt!=4:
      packed=e.half_rne(e.bitfloat(value))
      value=e.bits(e.emit(f'call float @dx.op.legacyF16ToF32(i32 131, i32 {packed})'))
     if targetfmt==10 and fmt!=10:value=e.bits(e.fp8(e.fp8_rne(e.bitfloat(value),config['arg1']=='1')))
     outputs.append(value)
   elif op=='extract':
    if fmt!=6:raise ValueError('extract currently F32 only')
    value='0'
    for j,source in enumerate(inputs):
     cond=e.emit(f'icmp eq i32 {config["arg0"]}, {j}');value=e.emit(f'select i1 {cond}, i32 {source}, i32 {value}')
    outputs=[value]
   else:
    value=config['arg1']
    if fmt==4:value=e.bits(e.emit(f'call float @dx.op.legacyF16ToF32(i32 131, i32 {value})'))
    for j,old in enumerate(inputs):
     fillvalue=value
     if fmt==10:fillvalue=e.bits(e.fp8(e.op('and',e.op('lshr',value,(j%4)*8),255)))
     cond=e.emit(f'icmp eq i32 {config["arg0"]}, {j//4 if fmt==10 else j}')
     outputs.append(e.emit(f'select i1 {cond}, i32 {fillvalue}, i32 {old}'))
  elif op=='fill':
   at=calls[0]['line'];fmt=calls[0]['data']&15;value=calls[0]['arg0']
   if calls[0]['data']&~0xff or fmt!=6:raise ValueError('fill currently F32 only')
   outputs=[value]*8
  elif op=='elementwise':
   if config['data']!=0x26 or config['arg0']!='1' or config['arg1']!='0':raise ValueError('elementwise currently F32 add only')
   inputs=[c[a] for c in calls[:8] for a in ('arg0','arg1')]
   outputs=[e.bits(e.op('fadd',e.bitfloat(inputs[j]),e.bitfloat(inputs[8+j]),'float')) for j in range(8)]
  else:raise ValueError(f'not yet lowered: {op}')
  generated='\n'.join(e.lines)
  outcalls=(calls if op=='length' else ([calls[-1]] if op=='extract' else [c for c in calls if c['phase']==(1 if op=='fill' else 2)])) if op!='store' else []
  for c in calls:edits[c['line']]=f'  {c["result"]} = add i32 0, 0';removed+=1
  for c,v in zip(outcalls,outputs):edits[c['line']]=f'  {c["result"]} = add i32 {v}, 0'
  edits[at]=generated+'\n'+edits[at]
 def original_line(line):
  if ' = phi ' in line:
   line=re.sub(r',\s*%(\d+)\s*\]',lambda m:', %'+tails.get(m[1],m[1])+' ]',line)
  return line
 result='\n'.join(edits.get(n,original_line(line)) for n,line in enumerate(lines,1))
 if loop_mode:result+=f'\n!{loop_metadata} = distinct !{{!{loop_metadata}, !{loop_metadata+1}}}\n!{loop_metadata+1} = !{{!"llvm.loop.unroll.disable"}}\n'
 # Give all original SSA values/blocks names so inserting instructions cannot
 # change LLVM's implicit numeric numbering. Entry block is originally %0.
 result=re.sub(r'%([0-9]+)\b',r'%v\1',result)
 result=re.sub(r'^; <label>:(\d+).*$',r'v\1:',result,flags=re.M)
 result=re.sub(r'^(\d+):',r'v\1:',result,flags=re.M)
 result=re.sub(r'(define void @[^\n]+\{)',r'\1\nv0:',result)
 declarations=['declare i32 @dx.op.atomicBinOp.i32(i32, %dx.types.Handle, i32, i32, i32, i32, i32)','declare i32 @dx.op.legacyF32ToF16(i32, float)','declare i32 @dx.op.waveGetLaneIndex(i32)','declare float @dx.op.waveReadLaneAt.f32(i32, float, i32)','declare float @dx.op.legacyF16ToF32(i32, i32)','declare void @dx.op.rawBufferStore.i32(i32, %dx.types.Handle, i32, i32, i32, i32, i32, i32, i8, i32)']
 if mad_mode:declarations.append('declare float @dx.op.tertiary.f32(i32, float, float, float)')
 for d in declarations:
  name=d.split('@')[1].split('(')[0]
  if not re.search(r'^declare .*@'+re.escape(name)+r'\(',result,re.M):result+='\n'+d+'\n'
 # Mark wave operations in entry-point shader flags (DXIL bit19).
 result=re.sub(r'(!\d+ = !\{i32 0, i64 )(\d+)',lambda m:m[1]+str(int(m[2])|(1<<19)),result)
 # Drop declarations whose original intrinsic calls were completely removed.
 result='\n'.join(line for line in result.splitlines() if not (line.startswith('declare ') and len(re.findall(re.escape(re.search(r'@([^ (]+)',line)[1])+r'\(',result))==1))
 # All emitted ops target DXIL1.6/SM6.6; explicitly validate against local DXC1.7.
 version=re.search(r'!dx.valver = !\{!(\d+)\}',result)
 if version:result=re.sub(r'^!'+version[1]+r' = !\{i32 1, i32 \d+\}', '!'+version[1]+' = !{i32 1, i32 7}',result,flags=re.M)
 return result,{'removed_magic_calls':removed,'operations':report['counts'],'experimental':True}
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('input',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
 s,r=lower(a.input.read_text());a.output.write_text(s);print(json.dumps(r))
