"""Compare raw per-encoder GPU ticks in instrumented worker blocks only."""
from pathlib import Path
from statistics import median
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from overlap_report import timings, require


def parse(text, count):
    profile={}
    for frame, first, values in re.findall(r'CUBE_PASS frame=(\d+) first=(\d+) ticks=([0-9,]+)\r?\n',text):
        i,p=int(frame),int(first)
        ticks=list(map(int,values.split(',')))
        require(p in (2,154) and len(ticks)==(147 if p==2 else 35) and min(ticks)>0,
                'bad GPU timestamp row')
        require((i,p) not in profile,'duplicate GPU timestamp')
        profile[i,p]=ticks
    require(set(profile)=={(i,p) for i in range(2,4*count,4) for p in (2,154)},'missing timestamp')
    return profile


def worker(path, count, trim=8):
    rows=timings(path,count,True,True,True)
    profile=parse((path/'game.log').read_text(errors='replace'),count)
    frames=[i for i in range(2,4*count,4) if rows[i+count]['mode']=='worker' and rows[i+count]['local']>=trim]
    require(len(frames)>=8,'short worker sample')
    return {p+j:median(profile[i,p][j] for i in frames)
            for p,n in [(2,147),(154,35)] for j in range(n)}


if __name__=='__main__':
    import json
    print(json.dumps(worker(Path(sys.argv[1]),int(sys.argv[2])),indent=2))
