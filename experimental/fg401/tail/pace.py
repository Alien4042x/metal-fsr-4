"""Measure CPU submissions on the DXGI swapchain created by the AMD wrapper."""
import re
from statistics import median
from probe import need

# The initial 20-input trace showed tightly paired calls for the first 9
# inputs. Keep the startup data separate and use one fixed cut for both runs.
STARTUP=10
EVENT=re.compile(
    r'FG401_OUT index=(\d+) frame=(\d+) generated=([01]) callback=(\d+) start=(\d+) end=(\d+) '
    r'hr=([0-9a-f]{8}) api=([01]) sync=(\d+) flags=(\d+) same=([01])')


def distribution(values):
    seq=sorted(values)
    need(seq and seq[0]>0,'missing or nonpositive interval')
    return dict(count=len(seq),min_ms=seq[0],median_ms=median(seq),
                p95_ms=seq[(95*len(seq)-1)//100],max_ms=seq[-1])


def measure(text,n,*,spacing=False):
    lines=text.splitlines()
    def matching(prefix):
        return [s for s in lines if s.startswith(prefix)]
    need(matching('FG401_CHAIN')==['FG401_CHAIN created=1 distinct=1'],'unverified replacement chain')
    headers=matching('FG401_PACE')
    need(len(headers)==1,'missing or duplicate clock')
    header=re.fullmatch(r'FG401_PACE hz=(\d+) calls=(\d+) callbacks=(\d+)',headers[0])
    need(header and int(header[1])>0 and int(header[2])==int(header[3])==2*n,'incomplete backend events')
    rate=int(header[1])
    rows=matching('FG401_OUT')
    need(n>STARTUP+1 and len(rows)==2*n,'wrong presentation count')
    cb,starts,ends,settings=[],[],[],set()
    for i,line in enumerate(rows):
        m=EVENT.fullmatch(line)
        need(m and tuple(map(int,m.group(1,2,3)))==(i,i//2,1-i%2),'wrong AMD output order')
        a,b,c=map(int,m.group(4,5,6))
        need(m[7]=='00000000' and m[11]=='1' and not int(m[10])&1,'failed or test-only submission')
        need(0<a<=b<=c and (not i or (a>cb[-1] and b>starts[-1] and b>=ends[-1])),
             'invalid callback or presentation timestamps')
        settings.add(tuple(map(int,m.group(8,9,10))))
        cb.append(a)
        starts.append(b)
        ends.append(c)
    need(len(settings)==1,'inconsistent swapchain mode')
    api,sync,flags=settings.pop()
    def gaps(values):
        return [(b-a)*1000/rate for a,b in zip(values,values[1:])]
    split=2*STARTUP
    all_gaps=gaps(starts)
    intervals=all_gaps[split:]
    typical=median(intervals)
    # Pairs are classified in submission order. No monitor scanout or input
    # latency is inferred from a CPU-side Present call.
    result=dict(source='DXGI Present entry',api=api,sync_interval=sync,flags=flags,
                calls=len(rows),startup_inputs=STARTUP,startup_gaps_ms=all_gaps[:split],
                all_intervals=distribution(all_gaps),steady=distribution(intervals),
                generated_to_real=distribution(intervals[::2]),real_to_generated=distribution(intervals[1::2]),
                callback_pair=distribution(gaps(cb)[split::2]),real_to_real=distribution(gaps(starts[split+1::2])),
                steady_calls_s=1000*len(intervals)/sum(intervals),
                steady_below_half_median=sum(x<typical/2 for x in intervals),
                steady_above_1_5_median=sum(x>typical*1.5 for x in intervals))


    if spacing:
        # The retained sequence starts with a generated frame. Its predecessor
        # belongs to startup. Use only complete real -> generated -> real triples.
        ticks=starts[split:]
        gaps_ticks=[b-a for a,b in zip(ticks,ticks[1:])]
        twice_error=sorted(abs(gaps_ticks[j]-gaps_ticks[j+1]) for j in range(1,len(gaps_ticks)-1,2))
        need(len(twice_error)==n-STARTUP-1,'incomplete midpoint samples')
        result.update(
            within_60hz_period=sum(t*60<=rate for t in gaps_ticks),
            midpoint=dict(samples=len(twice_error),
                          within_1_ms=sum(x*500<=rate for x in twice_error),
                          median_ms=median(twice_error)*500/rate,
                          p95_ms=twice_error[(95*len(twice_error)-1)//100]*500/rate,
                          max_ms=twice_error[-1]*500/rate))
    return result
