"""Verify matching full-frame A/B/B/A or B/A/A/B timings against reference and candidate captures."""
import argparse, csv, filecmp, json, statistics
from pathlib import Path
from probe import need
from verify import verify

def compare(captures,runs):
    need(len(captures)==2 and len(runs)==4,'two captures and four full runs required')
    paths=[p.resolve(strict=True) for p in [*captures,*runs]]
    need(len(set(paths))==6,'duplicate run')
    results=[verify(p) for p in paths]
    meta=[json.loads((p/'run.json').read_text()) for p in paths]
    need(all(m['pixels'] and m['frames']==8 for m in meta[:2]),'missing pixel run')
    need(all(m.get('mode')=='gpu-timing' and not m['pixels'] for m in meta[2:]),'full GPU timings required')
    for key in ('width','height','scene_sha256','driver','provider'):
        need(len({m[key] for m in meta})==1,'mismatched '+key)
    for key in ('native_sha256','frames'):
        need(len({m[key] for m in meta[2:]})==1,'mismatched '+key)
    a,b=[m['shader_build'] for m in meta[:2]]
    builds=[m['shader_build'] for m in meta[2:]]
    need(a!=b and builds in ([a,b,b,a],[b,a,a,b]),'shader order')
    order=''.join('A' if v==a else 'B' for v in builds)
    def motion(p):
        with (p/'frames.csv').open() as f:
            return [(row['angle'],row['reset'],row['menu_open']) for row in csv.DictReader(f)]
    need(motion(paths[0])==motion(paths[1]),'different camera during capture')
    need(all(motion(p)==motion(paths[2]) for p in paths[3:]),'different camera during timing')
    for name in ('prev.rgba','generated.rgba','current.rgba'):
        need(filecmp.cmp(paths[0]/name,paths[1]/name,shallow=False),'pixel mismatch: '+name)
    out=dict(builds=[a,b],order=order,captures=[p.name for p in paths[:2]],identical_rgba=True,
             runs=[p.name for p in paths[2:]],resolution=results[0]['resolution'])
    for key in ('generation_gpu_median_ms','median_ms','p95_ms','outputs_s_with_drain'):
        values=[r[key] for r in results[2:]]
        reference=statistics.mean(v for v,k in zip(values,order) if k=='A')
        candidate=statistics.mean(v for v,k in zip(values,order) if k=='B')
        out[key]=dict(values=values,reference=reference,candidate=candidate,
                      change_percent=(candidate/reference-1)*100)
    return out

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('captures',type=Path,nargs=2)
    p.add_argument('runs',type=Path,nargs=4)
    a=p.parse_args()
    print(json.dumps(compare(a.captures,a.runs),indent=2))
