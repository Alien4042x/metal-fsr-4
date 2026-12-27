"""Measure a steady KCD2 interval from the game's diagnostic files, even while running."""
import argparse
from collections import Counter
import csv
import io
import json
import math
import re
from pathlib import Path
import statistics


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def complete(path):
    data = path.read_bytes()
    check(b'\n' in data, f'no complete lines in {path.name}')
    return data[:data.rindex(b'\n')+1].decode(errors='replace')


def intervals(log, first, last):
    times, groups = [], 0
    prev = first
    for line in log.splitlines():
        if 'metal-HUD: ' not in line:
            continue
        row = line.split('metal-HUD: ', 1)[1].strip().split(',')
        end = int(row[0])
        if not first < end <= last:
            continue
        check(len(row) >= 5 and len(row) % 2, 'incomplete Metal HUD record')
        values = list(map(float, row[1:]))
        check(all(math.isfinite(v) and v >= 0 for v in values), 'invalid HUD number')
        batch = values[2::2]  # duration, GPU duration, ...
        check(min(batch) > 0, 'zero frame interval')
        if end - len(batch) < first:
            continue
        check(end - len(batch) >= prev, 'overlapping HUD samples')
        times.extend(batch)
        groups += 1
        prev = end
    check(groups >= 2 and len(times) >= .6*(last-first), 'insufficient Apple HUD coverage')
    def quantile(p):
        return sorted(times)[math.ceil(len(times)*p)-1]
    return dict(samples=len(times), fps=round(1000/statistics.mean(times), 2),
                p10_ms=quantile(.10), median_ms=statistics.median(times), p95_ms=quantile(.95),
                p99_ms=quantile(.99), over33ms=sum(t > 1000/30 for t in times))


def generation_time(trace, first, last):
    # Sequence is the number of completed outputs. AMD frame IDs can skip
    # after leaving a menu, so don't use frame ID as the output counter.
    pattern = (r' DONE sequence=(\d+) frame=\d+ metal=182 dx12=9 shared=1 '
               r'gpu_ms=([0-9.]+) wall_ms=([0-9.]+)')
    points = [(int(n), float(gpu), float(wall)) for n, gpu, wall in re.findall(pattern, trace)
              if first < int(n) <= last]
    expected = [n for n in range(first+1, min(last, 5)+1)]
    expected += list(range((first//60+1)*60, last+1, 60))
    check([n for n, _, _ in points] == expected, 'missing or repeated FG timing sample')
    check(all(math.isfinite(x) and x > 0 for _, g, w in points for x in (g, w)), 'invalid FG timing')
    if not points:
        return None
    return dict(sequence_bounds_exclusive_inclusive=[first, last], n=len(points),
                metal_ms_median=statistics.median(p[1] for p in points),
                fg_ms_median=statistics.median(p[2] for p in points))


def compute_samples(trace, timings):
    check(timings and trace.count(' ASYNC enabled=1\n')==1 and ' ASYNC_FALLBACK ' not in trace,
          'no continuous asynchronous session')
    first,last=timings['sequence_bounds_exclusive_inclusive']
    rows=[(int(n),int(q),int(tid),float(h),float(m),float(t)) for n,q,tid,h,m,t in re.findall(
        r' ASYNC_DONE sequence=(\d+) type=(\d+) tid=(\d+) head_ms=([\d.]+) middle_ms=([\d.]+) tail_ms=([\d.]+)',trace)
          if first<int(n)<=last]
    check([n for n,*_ in rows]==[n for n in range(first+1,last+1) if n<=5 or n%60==0]
          and len(rows)==timings['n'] and len({row[2] for row in rows})==1 and
          all(q==2 and tid>0 and all(math.isfinite(x) and x>=0 for x in waits)
              for _,q,tid,*waits in rows),'missing compute evidence')
    return dict(n=len(rows),queue_type=2,**{name+'_ms_median':statistics.median(r[i] for r in rows)
                for i,name in enumerate(('head','middle','tail'),3)})


def cadence_gaps(rows):
    # These are host-side intervals between the game's Present calls.
    # HUD samples can omit a pause, e.g. while the window has lost focus.
    pairs=[(int(b['time_us'])-int(a['time_us']),int(b['time_us'])) for a,b in zip(rows,rows[1:])]
    check(pairs and min(pairs)[0]>0,'invalid time between game calls')
    longest,end=max(pairs)
    return dict(max_ms=longest/1000,max_end_us=end,over50ms=sum(t>50000 for t,_ in pairs),
                over100ms=sum(t>100000 for t,_ in pairs))


def present_lead(rows):
    # Absolute differences need a zero origin. They include callback work in
    # flight and cannot identify the time at which the monitor scanned out.
    counts=Counter()
    for r in rows:
        if not r['dxgi_hr']:
            continue
        check(r['dxgi_hr']==r['stats_hr']=='00000000' and r['dxgi_count']==r['stats_count'],
              'inconsistent DXGI count for presentation lead')
        counts[int(r['game_ok'])+int(r['generated'])-int(r['dxgi_count'])]+=1
    check(counts and min(counts)>=0,'invalid presentation lead')
    return dict(sorted(counts.items()))


PROVIDERS = {'amd401': '4.0.1 id=f600000081000001', 'amd402': '4.0.2 id=f600000001000002'}


def verify_provider(mode, trace):
    check(mode in PROVIDERS, 'unsupported FG provider')
    check(f'CONTEXT version={PROVIDERS[mode]} shaders=78 mode=fast ' in trace and
          ' ERROR ' not in trace, 'check DXGI provider and errors')


def check_generation(game, generated, captured, mixed):
    check(generated == captured and 0 < generated <= game, 'inconsistent captures or generated count')
    if mixed:
        check(generated < game, 'not a mixed FG interval')
    else:
        check(generated == game, 'not a continuous 2x FG interval')


def generation_runs(rows):
    # Each row ends one game Present. Ignore both edges of the window:
    # we only know whether generation changed between adjacent intervals.
    check(len(rows)>=3, 'short generation window')
    flags=[]
    for a,b in zip(rows,rows[1:]):
        def diff(k):
            return int(b[k])-int(a[k])
        step=diff('generated')
        check(diff('game_ok')==1 and diff('captured')==step and step in (0,1),
              'generation is not aligned with game frames')
        flags.append(step)
    return dict(stops=sum(a>b for a,b in zip(flags,flags[1:])),
                starts=sum(a<b for a,b in zip(flags,flags[1:])),
                consecutive_generated_pairs=sum(a==b==1 for a,b in zip(flags,flags[1:])))


def measure(folder, seconds=10, end=None, baseline=False, log_offset=0, steam_log=None, require_async=False,
            originals_only=False, mixed=False):
    check(sum(map(bool, (baseline, originals_only, mixed))) <= 1 and
          not (require_async and (baseline or originals_only)), 'conflicting measurement modes')
    check(math.isfinite(seconds) and seconds > 0, 'invalid duration')
    data = list(csv.DictReader(io.StringIO(complete(folder/'cadence.csv'))))
    check(data and all(None not in row and None not in row.values() for row in data), 'missing counters')
    samples = [i for i, row in enumerate(data) if row['dxgi_hr'] and
               (end is None or int(row['time_us']) <= end)]
    check(len(samples) >= 2, 'no DXGI window')
    j = samples[-1]
    b = data[j]
    start = int(b['time_us'])-seconds*1e6
    i = next((p for p in reversed(samples) if int(data[p]['time_us']) <= start), None)
    check(i is not None, 'window too short')
    a = data[i]
    duration = (int(b['time_us'])-int(a['time_us']))/1e6
    expected_mode='idle' if baseline else a['mode']
    size=(int(a['render_width']),int(a['render_height']))
    check(size in ((2024,847),(1720,720),(1146,480),(2293,960)) or (baseline and size==(0,0)),
          'unknown render size')
    counters = 'game_ok generated failures captured queue_copies missing other_status'.split()
    def delta(k):
        return int(b[k])-int(a[k])
    prev = None
    for r in data[i:j+1]:
        check(r['mode']==expected_mode and [int(r[k]) for k in ('width','height','render_width','render_height')]==
              [3440,1440,*size], 'mode or size changed in selected interval')
        if prev is not None:
            check(int(r['time_us'])>int(prev['time_us']) and
                  all(int(r[k]) >= int(prev[k]) for k in counters), 'counter reset')
        if r['dxgi_hr'] or r['stats_hr']:
            check(r['dxgi_hr']==r['stats_hr']=='00000000' and r['dxgi_count'].isdigit()
                  and r['stats_count'].isdigit(), 'DXGI counters unavailable')
        prev = r
    check(delta('game_ok') + delta('other_status') == j-i, 'incomplete game records')
    check(delta('dxgi_count')>0 and abs(delta('dxgi_count')-delta('stats_count'))<=2,
          'presentation counters disagree')
    trace = complete(folder/'dxgi.log')
    if baseline:
        check('SWAP_READY sdk=1 queue=1' in trace and not delta('generated'), 'active FG during baseline')
    else:
        verify_provider(expected_mode, trace)
    if originals_only:
        check(delta('game_ok')>0 and delta('dxgi_count')==delta('game_ok') and
              not any(delta(k) for k in ('generated','captured','other_status','failures','missing')),
              'not a continuous originals-only interval')
    elif not baseline:
        check('metal=182 dx12=9 shared=1' in trace and
              delta('generated')>0, 'check DXGI trace and generated count')
        # The provider remains selected in menus and while the game stops
        # supplying FSR inputs. Do not mix those intervals with 2x generation.
        check_generation(delta('game_ok'), delta('generated'), delta('captured'), mixed)
        check(not any(delta(k) for k in ('other_status', 'failures', 'missing')),
              'failed present or missing scene capture')
        check(abs(delta('dxgi_count') - delta('game_ok') - delta('generated')) <= 2,
              'DXGI present count disagrees with generated frames')
    check(log_offset >= 0, 'invalid log offset')
    with (steam_log or folder/'steam.log').open('rb') as log:
        log.seek(log_offset)
        hud = log.read().rpartition(b'\n')[0].decode(errors='replace')
    result = dict(mode=expected_mode, render=size if size[0] else None,
                start_us=int(a['time_us']), end_us=int(b['time_us']), duration_s=duration,
                **{k: delta(k) for k in counters}, dxgi=delta('dxgi_count'), stats=delta('stats_count'),
                game_fps=round(delta('game_ok')/duration, 2), dxgi_fps=round(delta('dxgi_count')/duration, 2),
                sparse_durations=None if (baseline or originals_only) else generation_time(
                    trace, int(a['generated']), int(b['generated'])),
                hud=intervals(hud, int(a['dxgi_count']), int(b['dxgi_count'])))
    if originals_only:
        result['originals_only']=True
    if mixed:
        result['mixed']=True
        result['generation_transitions']=generation_runs(data[i:j+1])
        result['generated_per_original']=round(delta('generated')/delta('game_ok'),4)
        result['without_generated']=delta('game_ok')-delta('generated')
    if require_async:
        result['compute']=compute_samples(trace,result['sparse_durations'])
        result['game_present_gaps']=cadence_gaps(data[i:j+1])
        first=data[0]
        if first['game_ok']=='1' and first['generated']=='0' and first['dxgi_count']=='1':
            result['present_lead_histogram']=present_lead(data[i:j+1])
        result['hud']['coverage']=round(result['hud']['samples']/result['dxgi'],4)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--seconds', default=10, type=float)
    parser.add_argument('--end-us', type=int)
    parser.add_argument('--baseline', action='store_true')
    parser.add_argument('--log-offset', type=int, default=0)
    parser.add_argument('--steam-log', type=Path)
    parser.add_argument('--require-async', action='store_true')
    parser.add_argument('--originals-only', action='store_true',
                        help='require an active FG provider with only original frames presented')
    parser.add_argument('--mixed', action='store_true',
                        help='require both generated frames and originals without generation')
    args = parser.parse_args()
    try:
        print(json.dumps(measure(args.folder, args.seconds, args.end_us, args.baseline,
                                 args.log_offset,args.steam_log,args.require_async,args.originals_only,args.mixed), indent=2))
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))
