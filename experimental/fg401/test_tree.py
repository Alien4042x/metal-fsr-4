"""Evaluate the emitted selector for all 16 K values and test a saved shader."""
import os, re, sys
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'ags_lowering'))
from lower_ags import Emitter,lower

def check_selector():
    e=Emitter()
    out=e.tree_select([f'%b{i}' for i in range(8)],'%k')
    for k in range(16):
        registers={'%k':k,**{f'%b{i}':i for i in range(8)}}
        for line in e.lines:
            dest,expr=line.strip().split(' = ')
            op=expr.replace(',','').split()
            if op[0]=='and':v=registers[op[2]] & int(op[3])
            elif op[:3]==['icmp','ne','i32']:v=registers[op[3]]!=int(op[4])
            elif op[0]=='select':v=registers[op[4] if registers[op[2]] else op[6]]
            else:raise ValueError(expr)
            registers[dest]=v
        if registers[out]!=k//2:raise ValueError(f'wrong K={k}')

def check_shader(path):
    text=path.read_text()
    with patch.dict(os.environ,{'WMMA_LOOP_MATMUL':'1'},clear=True):
        base,stats=lower(text)
        os.environ['WMMA_TREE_SELECT']='1'
        other,info=lower(text)
        os.environ['WMMA_PAIR_K']='1'
        try:lower(text)
        except ValueError as exc:
            if 'tree requires' not in str(exc):raise
        else:raise ValueError('incompatible modes')
    n=stats['operations']['matmul']
    if not n or info!=stats or base==other:raise ValueError('unchanged or missing graph')
    for op in ('fmul float','fadd float','call float @dx.op.waveReadLaneAt','call %dx.types.ResRet.i32 @dx.op.rawBufferLoad'):
        if not base.count(op) or base.count(op)!=other.count(op):raise ValueError(op)
    if len(re.findall(r'and i32 %wmk\d+, (2|4|8)$',other,re.M))!=3*n:raise ValueError('selector count')
    print(path.name,n,'matmuls, arithmetic counts unchanged')
if __name__=='__main__':
    check_selector()
    for f in sys.argv[1:]:check_shader(Path(f))
    print('PASS tree selection')
