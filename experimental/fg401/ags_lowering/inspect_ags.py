#!/usr/bin/env python3
"""Inspect supported AGS sequences in DXC textual IR; never rewrite shader code.

Limited to createHandleFromBinding + annotateHandle and literal magic offsets.
Unknown/dynamic magic calls or incomplete sequences fail closed. Counts are static.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
import re

MAGIC_SPACE = 2147420894
NAMES = {0x28:'matmul',0x29:'load',0x2a:'store',0x2f:'element_fill',0x31:'length',0x32:'copy',0x2d:'lds_load',0x2e:'lds_store',0x30:'extract',0x33:'fill',0x35:'elementwise'}
RET = [0,1,2,3,16,17,18,19]
PAIR = [0,1,16,17]
SSA = r'%[\w.]+'
CALL = re.compile(r'('+SSA+r') = call i32 @dx\.op\.atomicCompareExchange\.i32\(i32 79, %dx.types.Handle ('+SSA+r'), i32 ([^,]+), i32 undef, i32 undef, i32 ([^,]+), i32 ([^)]+)\)')


def inspect(text):
    definitions = {}; magic = set(); calls = []; errors = []
    lines = text.rstrip('\x00').splitlines()
    for number, line in enumerate(lines, 1):
        definition = re.match(r'\s*('+SSA+r') = (.*)', line)
        if definition:
            result, expression = definition.groups(); definitions[result] = expression
            if '@dx.op.createHandleFromBinding' in expression and re.search(r'i32 '+str(MAGIC_SPACE)+r', i8 1', expression):
                magic.add(result)
            if '@dx.op.annotateHandle' in expression:
                source = re.search(r'%dx.types.Handle ('+SSA+r')', expression)
                if source and source[1] in magic: magic.add(result)
        if '@dx.op.atomicCompareExchange.i32(' not in line or line.startswith('declare'): continue
        m = CALL.search(line)
        if not m:
            errors.append({'line':number,'reason':'unrecognized atomic call syntax'});continue
        result, handle, raw, a, b = m.groups()
        if handle not in magic: continue
        if not raw.isdecimal():
            errors.append({'line':number,'reason':'dynamic magic opcode'});continue
        code = int(raw)
        if code >> 28 != 5 or code & 0x0c000000:
            errors.append({'line':number,'reason':'invalid magic encoding'});continue
        op=code&255
        if op not in NAMES:
            errors.append({'line':number,'reason':f'unsupported opcode {op:#x}'});continue
        calls.append(dict(line=number,result=result,opcode=op,phase=(code>>24)&3,data=(code>>8)&65535,arg0=a,arg1=b))
    groups=[]; i=0
    while i<len(calls):
        start=calls[i];op=start['opcode']
        if op==0x31: pattern=[(0,None)]
        elif op==0x28: pattern=[(0,(reg<<8)|p) for reg in [1,2,3] for p in PAIR]+[(1,None)]+[(2,p) for p in RET]
        elif op in (0x29,0x2d): pattern=[(0,0),(1,None)]+[(2,p) for p in RET]
        elif op in (0x2a,0x2e): pattern=[(0,0)]+[(1,p) for p in PAIR]+[(2,None)]
        elif op==0x30: pattern=[(0,p) for p in PAIR]+[(1,None)]
        elif op==0x33: pattern=[(0,None)]+[(1,p) for p in RET]
        elif op==0x35: pattern=[(0,(reg<<8)|p) for reg in [1,2] for p in PAIR]+[(1,None)]+[(2,p) for p in RET]
        else: pattern=[(0,p) for p in PAIR]+[(1,None)]+[(2,p) for p in RET]
        chunk=calls[i:i+len(pattern)]
        if len(chunk)!=len(pattern) or any(c['opcode']!=op or c['phase']!=phase or (data is not None and c['data']!=data) for c,(phase,data) in zip(chunk,pattern)):
            errors.append({'line':start['line'],'reason':'incomplete or unsupported '+NAMES[op]+' sequence'});break
        if any(re.match(r'\s*(?:br |switch |ret |; <label>)', line) for line in lines[start['line']-1:chunk[-1]['line']]):
            errors.append({'line':start['line'],'reason':'sequence crosses control-flow boundary'});break
        group={'operation':NAMES[op],'lines':[start['line'],chunk[-1]['line']],'calls':chunk}
        config=next((c for c in chunk if c['phase']==1),None)
        if op==0x28: group['matrix_opcode']=config['data']
        if op in [0x29,0x2a]:
            config=chunk[1] if op==0x29 else chunk[-1]
            group.update(type_code=config['data'],offset=start['arg0'],stride=start['arg1'])
            # The synthetic load between magic phases identifies the real buffer.
            hook=config['arg0'];extract=definitions.get(hook,'')
            raw_result=re.search(r'extractvalue %dx.types.ResRet.i32 ('+SSA+r'), 0',extract)
            raw_load=definitions.get(raw_result[1],'') if raw_result else ''
            match=re.search(r'@dx.op.rawBufferLoad.i32\(i32 139, %dx.types.Handle ('+SSA+r'), i32 '+re.escape(start['result'])+r',',raw_load)
            if not match: errors.append({'line':config['line'],'reason':'unresolved load/store resource hook'})
            else: group['resource_handle']=match[1]
        if op in (0x2d,0x2e):
            config=chunk[1] if op==0x2d else chunk[-1]
            group.update(type_code=config['data'],offset=start['arg0'],stride=start['arg1'])
            hook=config['arg0'];atomic=definitions.get(hook,'')
            match=re.search(r'atomicrmw add i32 addrspace\(3\)\* ('+SSA+r'), i32 0 ',atomic)
            gep=definitions.get(match[1],'') if match else ''
            pointer=re.search(r'getelementptr (\[\d+ x i32\]), \[\d+ x i32\] addrspace\(3\)\* (@[^,]+), i32 0, i32 '+re.escape(start['result'])+r'$',gep)
            if not pointer:errors.append({'line':config['line'],'reason':'unresolved LDS resource hook'})
            else:group.update(lds_type=pointer[1],lds_global=pointer[2],lds_hook=hook)
        groups.append(group);i+=len(pattern)
    return {'ir_sha256':hashlib.sha256(text.encode()).hexdigest(),'magic_calls':len(calls),
            'complete_sequences':len(groups),'counts':dict(Counter(g['operation'] for g in groups)),
            'errors':errors,'sequences':groups,'executable_translation':False}

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('input',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    raw=gzip.decompress(a.input.read_bytes()) if a.input.suffix=='.gz' else a.input.read_bytes()
    result=inspect(raw.decode());a.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='sequences'},indent=2))
    raise SystemExit(bool(result['errors']))
