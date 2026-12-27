"""Reconcile D3D12 timestamps with the PE call and Metal command duration."""
import math
import re
import statistics
import gpu_timeline as gpu
from gpu_timeline import need, records


def intervals(game, dxgi, count, block):
    gpu.analyze(game, dxgi, count, block)
    need(game.count('TRANSFER_SEPARATE scene=1') == 1, 'scene and transfers must be separate')
    (sg, sc, hz), = records(game, 'SCENE_CLOCK', ['gpu', 'cpu', 'hz'], 1)
    scene = records(game, 'SCENE_STAMP', 'seq freq end display hud'.split(), count)
    jobs = records(dxgi, 'STAMP', ['seq', 't0'], count)
    marks = records(game, 'TRANSFER_STAMP',
                    'seq begin read upload enter mapped returned unmapped'.split(), count)
    metal = records(game, 'TRANSFER_METAL',
                    'seq alias_ns encode_ns submit_ns complete_ns start_ns end_ns'.split(), count)
    times = re.findall(r'^DLL_NATIVE_FRAME frame=(\d+) gpu_ms=([0-9.]+)$', game, re.M)
    need(len(times) == count, 'missing Metal times')
    groups = {'48': [], '56': []}
    for i, (s, job, transfer, native, elapsed) in enumerate(zip(scene, jobs, marks, metal, times)):
        seq, freq, end, display, hud = s
        sid, begin, read, upload, enter, mapped, returned, unmapped = transfer
        mid, alias, encode, submit, complete, start, stop = native
        jid, fg = job
        need(i+1 == seq == sid == mid == jid == int(elapsed[0]), 'mismatched transfer')
        need(end <= begin < read <= upload <= display <= hud <= fg and
             0 < enter <= mapped < returned <= unmapped and 0 < submit <= start < stop <= complete,
             'invalid transfer order')
        # Calibrate QPC once on the direct queue. Metal timestamps are only
        # compared with the native clock and the reported GPU duration.
        def relative(qpc):
            return (sg-end)*1000/freq + (qpc-sc)*1000/hz

        scale = 1000/freq
        duration = float(elapsed[1])
        need(math.isfinite(duration) and duration > 0 and abs((stop-start)/1e6-duration)<.00001,
             'invalid Metal duration')
        parts = dict(submit_ms=(begin-end)*scale,
                     read_ms=(read-begin)*scale,
                     to_cpu_ms=relative(enter)-(read-end)*scale,
                     map_ms=(mapped-enter)*1000/hz,
                     aliases_ms=alias/1e6,
                     encode_ms=encode/1e6,
                     upscaler_ms=duration,
                     queue_ms=(start-submit)/1e6,
                     completion_ms=(complete-stop)/1e6,
                     call_overhead_ms=(returned-mapped)*1000/hz-(alias+encode+complete-submit)/1e6,
                     unmap_ms=(unmapped-returned)*1000/hz,
                     to_gpu_ms=(upload-end)*scale-relative(unmapped),
                     upload_display_ms=(display-upload)*scale,
                     hud_ms=(hud-display)*scale,
                     pre_fg_ms=(fg-hud)*scale)
        total = (fg-end)*scale
        need(abs(total-sum(parts.values())) < 1e-5 and min(parts.values()) >= -.01,
             f'inconsistent bridge clocks at {seq}: {parts}')
        if 8 <= i % block < block-2:
            groups['56' if i//block % 2 else '48'].append(dict(parts, total_ms=total))
    return groups


def summarize(game, dxgi, count, block):
    result = {}
    for key, rows in intervals(game, dxgi, count, block).items():
        result[key] = dict(n=len(rows))
        for fn in (statistics.mean, statistics.median):
            result[key][fn.__name__] = {k: round(fn(r[k] for r in rows), 4) for k in rows[0]}
    return result
