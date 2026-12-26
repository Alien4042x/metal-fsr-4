"""Checks of stage timings, image constraints and mirrored run order."""
import run, probe
from test_verify import rejects

def stages():
    for mode in probe.TAIL_MODES:
        starts=[] if mode=='control' else ([2 if mode in probe.STEM else 57 if mode in probe.FRONT else 91] if mode in probe.DOUBLE else [])+([156] if mode=='metal' else [154])
        indices=[i for start in starts for i in range(start,(149 if mode in probe.FULL_EARLY else 107) if start<=91 else 189)]
        s=''.join(f'TAIL_PIPELINE pso={k} width=32\n' for k in indices)
        mapped=int(mode in probe.MAPPED)
        count=len(indices)
        size=((92 if count in (127,182) else 88 if count==85 else 80 if count==51 else 64)<<20) if count else 0
        if mode in probe.SHARED:
            s+=f'FG401_SHARED bytes={run.SCRATCH} backing={(run.SCRATCH+65535)&~65535} in_place=1\n'
            size=0
        for i in range(20):
            s+=(f'FG401_TAIL frame={i} mode={mode} prepare=5 dx12={191-count} metal={count} '
                f'bytes={size} wall_ms=100.000000 native_ms={18*len(starts)}.000000\n')
            for stage in starts:
                s+=(f'FG401_STAGE frame={i} first={stage} gpu_ms=18.000000 cpu_in_ms={1-mapped}.000000 '
                    f'cpu_out_ms={1-mapped}.000000 call_ms=20.100000 mapped={mapped}\n')
            if mode in probe.STEM:
                s+=f'FG401_SPLIT frame={i} head_ms=10.000000 middle_ms=30.000000 tail_ms=19.800000\n'
        s+='FG401_DRAIN elapsed_s=3.0\n'
        def check(s):return run.check_log(s,mode,20,False,5 if mode in probe.STEM else 4)
        assert check(s)['generation_wall_median_ms']==100
        if mode in probe.SHARED:
            rejects(check,s.replace('in_place=1','in_place=0'))
            rejects(check,s.replace('FG401_SHARED','MISSING'))
            rejects(check,s.replace('bytes=0 ','bytes=96468992 '))
        if mode in probe.STEM:
            assert check(s)['split_ms']==dict(head=10,middle=30,tail=19.8)
            rejects(check,s.replace('head_ms=10','head_ms=11',1))
            rejects(check,s.replace('middle_ms=30','middle_ms=0',1))
            rejects(check,s.replace('FG401_SPLIT frame=0','FG401_SPLIT frame=1',1))
            rejects(check,s.replace('FG401_SPLIT','MISSING',1))
            rejects(run.check_log,s,mode,20,False,4)
        if mode in probe.FULL_EARLY:
            rejects(run.check_log,s,mode,20,False,3)
            assert count==(182 if mode in probe.STEM else 127)
        else:assert run.check_log(s,mode,20,False,3)==check(s)
        if mode in probe.FRONT:
            rejects(run.check_log,s,mode,20,False,2)
            rejects(check,s.replace(f'first={starts[0]}','first=91',1))
        else:
            assert run.check_log(s,mode,20,False,2)==check(s)
        if count:
            rejects(check,s.replace('FG401_STAGE','missing',1))
            rejects(check,s.replace('gpu_ms=18','gpu_ms=8',1))
            rejects(check,s.replace('cpu_in_ms=','cpu_in_ms=2',1))
            rejects(check,s.replace('mapped='+str(mapped),'mapped='+str(1-mapped),1))
            rejects(check,s.replace('call_ms=20','call_ms=120'))
            rejects(check,s.replace('metal='+str(count),'metal=0',1))
            rejects(check,s.replace(f'bytes={size}',f'bytes={size-1}',1))
    print('PASS stage variants and failure cases')

def comparisons():
    import benchmark
    import numpy as np
    from unittest.mock import patch
    from pathlib import Path
    a=np.zeros((7<<20)+16,dtype=np.uint8)
    b=a.copy()
    b[-1]=1
    x=a.copy()
    y=b.copy()
    x[3]=y[3]=1
    with patch.object(run,'SCRATCH',len(a)):
        assert benchmark.unchanged_delta(a,b,x,y)==1
        # Starting before pass 2 allows common writes below 5032080 only.
        b[4]=y[4]=1
        assert benchmark.unchanged_delta(a,b,x,y,stem=True)==1
        rejects(benchmark.unchanged_delta,a,b,x,y)
        y[4]=2
        rejects(lambda:benchmark.unchanged_delta(a,b,x,y,stem=True))
        b[4]=y[4]=0
        y[3]=0
        rejects(lambda:benchmark.unchanged_delta(a,b,x,y,stem=True))
        rejects(benchmark.unchanged_delta,a,b,x,y)
        y[3]=1
        x[-1]=1
        rejects(benchmark.unchanged_delta,a,b,x,y)
    records=[dict(tail=m,started_ns=i,pixels=False,tail_sha256={'build':m})
             for i,m in enumerate(['metal','fused','fused','metal'])]
    caps={r['tail']:dict(r) for r in records}
    results=[dict.fromkeys(benchmark.STATS,i+10) for i in [3,0,1,2]]
    def check(rs):
        return benchmark.timings([Path(str(i)) for i in range(4)],rs,results,[1]*4,caps)
    assert check(records)['fused']['median_ms']['mean']==10.5
    rejects(check,records[::-1])
    rejects(check,records[1:]+records[:1])
    rejects(check,[dict(r,tail_sha256={}) for r in records])
    rejects(check,records[:-1])
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        pair=[Path(tmp)/i for i in ('a','b')]
        for p in pair:
            p.mkdir()
            (p/'cube.log').write_text(''.join(f'FG401_TAIL frame={i} mode=dual prepare=5 dx12=140 '
                f'metal=51 bytes=83886080 wall_ms={t}.000000 native_ms=2.000000\n'
                for i,t in enumerate([99]*5+[50]*19+[53])))
        dist=benchmark.generation_distribution
        assert dist(pair,'dual',25)==dict(samples=40,within_50_ms=38,p95_ms=50,max_ms=53)
        assert dist(pair,'dual',25,5)==dict(dist(pair,'dual',25),within_15_ms=0,min_ms=50)
        for p in pair:
            log=p/'cube.log'
            log.write_text(log.read_text().replace('wall_ms=50.', 'wall_ms=15.'))
        assert dist(pair,'dual',25,5)['within_15_ms']==38
        for p in pair:
            log=p/'cube.log'
            text=log.read_text()
            for limit in [5,8,12]:
                text=text.replace('wall_ms=15.',f'wall_ms={limit}.',1)
            log.write_text(text)
        result=dist(pair,'dual',25,5,budgets=True)
        assert [result[f'within_{limit}_ms'] for limit in (5,8,12,15)]==[2,4,6,38]
        rejects(dist,pair,'front',25)
        rejects(dist,pair,'dual',24)
        rejects(dist,pair[:1],'dual',25)
        (pair[0]/'cube.log').write_text('')
        rejects(dist,pair,'dual',25)

if __name__=='__main__':
    stages()
    comparisons()
    print('PASS unchanged scratch regions, ordering and binary identity')
