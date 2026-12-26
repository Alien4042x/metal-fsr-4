"""Check actual emitted word addresses and packed FP8/FP16 inputs before conversion."""
import sys, re, os
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'ags_lowering'))
from lower_ags import Emitter,lower

class AddressCheck(Emitter):
    def __init__(self):
        super().__init__()
        self.reads=set()
    def fp8(self,b):return b
    def bits(self,v):return v
    def op(self,op,a,b,ty='i32'):
        return {'and':lambda:a&b,'xor':lambda:a^b,'lshr':lambda:a>>b,
                'add':lambda:a+b,'mul':lambda:a*b}[op]()&0xffffffff
    def emit(self,expr):
        if '@dx.op.rawBufferLoad' in expr:
            address,mask=map(int,re.search(r'i32 (\d+), i32 undef, i8 (\d+), i32 4',expr).groups())
            assert mask in (1,15) and address%4==0
            words=[address+i*4 for i in range(4 if mask==15 else 1)]
            self.reads.update(words)
            return address
        if expr.startswith('extractvalue'):
            address,index=map(int,expr.split('i32 ')[1].split(', '))
            return word(address+index*4)
        if 'legacyF16ToF32' in expr:return int(expr.split('i32 ')[2][:-1])
        if expr.startswith('icmp uge'):return int(expr.split()[3][:-1])>=16
        if expr.startswith('select'):
            fields=expr.replace(',','').split()
            return int(fields[4] if fields[2]=='True' else fields[6])
        raise ValueError(expr)

def word(a):
    return int.from_bytes(bytes((a+i)*73%256 for i in range(4)),'little')

def test():
    for fmt,size in [(10,1),(4,2)]:
        for lane in range(32):
            for pitch in (0,16,24,32,48,64):
                for offset in range(8):
                    e=AddressCheck()
                    base=e.address(0,lane,128|fmt,offset,pitch)
                    actual=e.transposed_load('handle',base,fmt)
                    a=[e.address(i,lane,128|fmt,offset,pitch) for i in range(8)]
                    expected=[(word(x&-4)>>((x&3)*8))&((1<<(8*size))-1) for x in a]
                    assert actual==expected and e.reads=={x&-4 for x in a},(fmt,lane,pitch,offset)
    print('PASS 3072 tile address and value cases')

def check(path):
    key='call %dx.types.ResRet.i32 @dx.op.rawBufferLoad'
    text=path.read_text()
    with patch.dict(os.environ,{'WMMA_LOOP_MATMUL':'1'},clear=True):
        base,stats=lower(text)
        os.environ['WMMA_VECTOR_LOAD']='1'
        other,info=lower(text)
    assert stats==info and base.count(key)>other.count(key)
    for op in ('fmul float','fadd float','call float @dx.op.waveReadLaneAt'):
        assert base.count(op)==other.count(op)
    print(path.name,base.count(key),'->',other.count(key))
if __name__=='__main__':
    test()
    for f in sys.argv[1:]:check(Path(f))
