"""Use a saved 20-input probe plus deterministic timing and failure cases."""
from pathlib import Path
import sys
import run
import pace
from test_verify import rejects


def test():
    n=20
    lines=['FG401_CHAIN created=1 distinct=1',f'FG401_PACE hz=1000000 calls={2*n} callbacks={2*n}']
    for i in range(2*n):
        t=1000+(i//2)*32000+(i%2)*(500 if i<20 else 16000)
        lines.append(f'FG401_OUT index={i} frame={i//2} generated={1-i%2} callback={t-20} start={t} end={t+5} '
                     'hr=00000000 api=0 sync=0 flags=512 same=1')
    text='\n'.join(lines)
    data=pace.measure(text,n)
    assert data['steady']['median_ms']==data['steady']['p95_ms']==16
    assert data['steady']['count']==19 and data['steady_calls_s']==62.5
    assert data['startup_gaps_ms'][:2]==[0.5,31.5]
    assert data['real_to_real']['median_ms']==32
    assert 'midpoint' not in data
    detail=pace.measure(text,n,spacing=True)
    assert detail['within_60hz_period']==19
    assert detail['midpoint']==dict(samples=9,within_1_ms=9,median_ms=0,p95_ms=0,max_ms=0)
    # Delay the first generated frame with two neighbours by 1.001 ms.
    for delay in (1000,1001):
        changed=lines.copy()
        changed[24]=changed[24].replace('start=353000 end=353005',
                                     f'start={353000+delay} end={353005+delay}')
        shifted=pace.measure('\n'.join(changed),n,spacing=True)
        assert shifted['midpoint']['max_ms']==delay/1000
        assert shifted['midpoint']['within_1_ms']==9-int(delay>1000)
        assert shifted['within_60hz_period']==18
    for target,replacement in [('hz=1000000','hz=0'),('calls=40','calls=0'),('generated=1','generated=0'),
            ('start=1000','start=0'),('index=3 ','index=2 '),('hr=00000000','hr=8000000a'),
            ('api=0','api=1'),('same=1','same=0'),('sync=0','sync=1'),('flags=512','flags=1'),
            ('distinct=1','distinct=0'),('callback=980','callback=1800')]:
        assert target in text
        rejects(pace.measure,text.replace(target,replacement,1),n)
    rejects(pace.measure,'\n'.join(lines[:-1]),n)
    rejects(pace.measure,text+'\n'+lines[-1],n)
    if len(sys.argv)>1:
        saved=Path(sys.argv[1]).read_text()
        result=pace.measure(saved,n)
        assert result['calls']==2*n and result['steady']['count']==19
        print(result['steady'])
    print('PASS startup, submission intervals, failed/missing/duplicate and reordered events')


if __name__=='__main__':test()
