"""Verify Lite completion for each frame, independently of the PE loader label."""
import math
import re
import statistics


def need(condition,message):
    if not condition:raise ValueError(message)


def measure(log,profiles,count,graph_sha=None):
    need(count>=12 and profiles,'too few frames')
    need(not any(s in log for s in ('FAIL DLL_NATIVE','FAIL native full frame','UNEXPECTED_FALLBACK')),
         'upscaler failure or fallback')
    markers=[line.strip() for line in log.splitlines() if line.startswith('CUBE_LITE ')]
    if graph_sha is not None:
        need(re.fullmatch('[a-f0-9]{64}',graph_sha) and 'NATIVE_NEURAL_CAP ' not in log,
             'unexpected graph or neural cap')
        expected=[f'CUBE_LITE model=FSR4L-i8 version=4.1.2 graph={graph_sha} render={w}x{h} display=3440x1440 '
                  'passes=10 depth=24 rcas=0.7000 mv=1.0000,1.0000 exposure=1.0000 alpha=1 reset=1'
                  for _,w,h in profiles]
        need(markers==expected,'unexpected 4.1.2 model or frame constants')
    else:
        need(not markers,'unexpected Lite path')
    phase=-1
    active=False
    times=[]
    for line in log.splitlines():
        if line.startswith('PROFILE_PROBE_BEGIN '):
            phase+=1
            need(not active and phase<len(profiles) and
                 line.strip()==f'PROFILE_PROBE_BEGIN phase={phase} name={profiles[phase][0]} frame={phase*count}',
                 'invalid block start')
            times.append([])
            active=True
        elif line.startswith('PROFILE_PROBE_END '):
            need(active and len(times[phase])==count and
                 line.strip()==f'PROFILE_PROBE_END phase={phase} name={profiles[phase][0]} frames={count}',
                 'incomplete native block')
            active=False
        elif 'DLL_NATIVE_FRAME ' in line:
            m=re.fullmatch(r'DLL_NATIVE_FRAME frame=(\d+) gpu_ms=(\d+(?:\.\d+)?)',line.strip())
            need(active and m and int(m[1])==len(times[phase])+1,'native frame skipped or malformed')
            ms=float(m[2])
            need(math.isfinite(ms) and ms>0,'missing GPU time')
            times[phase].append(ms)
    need(not active and len(times)==len(profiles),'incomplete native sequence')
    values=[v for i,t in enumerate(times) if profiles[i][0]=='performance' for v in t[8:-2]]
    need(values,'no Performance samples')
    return dict(native_frames=sum(map(len,times)),performance_samples=len(values),
                median_ms=round(statistics.median(values),3),
                p95_ms=round(sorted(values)[math.ceil(.95*len(values))-1],3),
                graph_sha256=graph_sha)
