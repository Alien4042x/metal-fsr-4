#!/usr/bin/env python3
"""Summarize bounded D3D12 command metadata around HUD-less capture."""

import argparse
import re
from pathlib import Path


def parse(text):
    start = re.findall(r'(?m)^HUD_COMMAND_TRACE_BEGIN frames=(\d+) max_events=(\d+)$', text)
    end = re.findall(r'(?m)^HUD_COMMAND_TRACE_END frames=(\d+) events=(\d+) dropped=(\d+)$', text)
    if len(start) != 1 or len(end) != 1:
        raise ValueError('capture missing or incomplete')
    expected_frames, limit = map(int, start[0])
    frames, events, dropped = map(int, end[0])
    if dropped or frames != expected_frames or not 1 <= frames <= events <= limit:
        raise ValueError(f'capture incomplete: {frames}/{expected_frames} frames, {dropped} dropped events')
    records = [[] for _ in range(frames)]
    sequence = 0
    for line in text.splitlines():
        if not line.startswith('HUD_COMMAND '):
            continue
        fields = dict(field.split('=', 1) for field in line.split()[1:])
        sequence += 1
        frame_id = int(fields['frame'])
        if int(fields['seq']) != sequence or not 0 <= frame_id < frames:
            raise ValueError('out-of-order event or frame outside the capture')
        records[frame_id].append(fields)
    if events != sequence or any(not f or f[-1]['event'] != 'present' for f in records):
        raise ValueError('capture lacks a complete frame through Present')
    return records


def classify(records):
    def recording(row):
        return row['list'], row['recording']

    handoffs = {recording(row) for row in records if row['event'] == 'fsr_handoff'}
    missing = records[-1]['missing'] == '1'
    if not handoffs:
        return 'no_fsr_handoff', missing
    tails = {(row['tail'], row['tail_recording']): (row['head'], row['head_recording']) for row in records
             if row['event'] == 'fsr_continuation' and (row['head'], row['head_recording']) in handoffs}
    draws = [row for row in records if row['event'] == 'backbuffer_draw' and row['full'] == '1']
    submissions = [row for row in records if row['event'] == 'submit']
    locations = set()
    seen = False
    for hud in (row for row in records if row['event'] == 'hud_to_shader'):
        seen = True
        hud_recording = recording(hud)
        parent = tails.get(hud_recording, hud_recording)
        if any(recording(draw) == hud_recording and int(draw['seq']) > int(hud['seq'])
               and any(recording(submit) == parent and int(submit['seq']) > int(draw['seq'])
                       for submit in submissions) for draw in draws):
            locations.add('fsr_continuation' if parent in handoffs else 'other_submitted_list')
    if not locations:
        return ('no_submitted_backbuffer_draw' if seen else 'no_named_shader_transition'), missing
    if len(locations) != 1:
        return 'ambiguous', missing
    return locations.pop(), missing


def check_generation(frames, backend):
    totals = []
    for frame in frames:
        present = frame[-1]
        results = [r for r in frame if r['event'] == 'edge_result']
        if (len(results) != 1 or results[0]['status'] != f'prepared_{backend}'
                or results[0]['source_frame'] != present['frame']
                or present['missing'] != '0' or present['captured'] != '1' or present['hr'] != '00000000'):
            raise ValueError(f'no successful {backend} queue capture in frame {present["frame"]}')
        if 'generated_total' not in present or 'callback_failures' not in present:
            raise ValueError('missing callback counters in trace')
        if present['callback_failures'] != '0':
            raise ValueError('generation callback failed')
        total = int(present['generated_total'])
        if total < 0 or (totals and total < totals[-1]):
            raise ValueError('invalid generation counter sequence')
        totals.append(total)
    if totals[-1] == totals[0]:
        raise ValueError('no generation counter increase observed during capture')
    return totals[0], totals[-1]


def inspect(path, expected=None, generation=None):
    frames = parse(path.read_text())
    for i, frame in enumerate(frames, 1):
        location, missing = classify(frame)
        print(f'Frame {i}: observed HUD transition / draw candidate = {location}, missing_hudless = {int(missing)}')
        if expected and (location != expected or not missing):
            raise ValueError(f'expected {expected} and missing_hudless_capture in frame {i}')
    if generation:
        first, last = check_generation(frames, generation)
        print(f'{generation} generation counter advanced from {first} to {last}. Display rate remains unmeasured.')
    else:
        print('The trace identifies command-list placement. A draw candidate does not prove which shader samples the HUD.')


def self_test():
    body = ('HUD_COMMAND_TRACE_BEGIN frames=1 max_events=512\n'
            'HUD_COMMAND event=fsr_continuation seq=1 frame=0 head=a head_recording=1 tail=b tail_recording=2\n'
            'HUD_COMMAND event=fsr_handoff seq=2 frame=0 list=a recording=1\n'
            'HUD_COMMAND event=hud_to_shader seq=3 frame=0 list=b recording=2\n'
            'HUD_COMMAND event=backbuffer_draw seq=4 frame=0 list=b recording=2 full=1\n'
            'HUD_COMMAND event=submit seq=5 frame=0 list=a recording=1\n'
            'HUD_COMMAND event=present seq=6 frame=0 missing=1\n'
            'HUD_COMMAND_TRACE_END frames=1 events=6 dropped=0\n')
    assert classify(parse(body)[0]) == ('fsr_continuation', True)
    second = body.replace('list=b', 'list=c').replace('event=submit seq=5 frame=0 list=a recording=1',
                                                     'event=submit seq=5 frame=0 list=c recording=2')
    assert classify(parse(second)[0]) == ('other_submitted_list', True)
    assert classify(parse(second.replace('recording=2 full=1', 'recording=2 full=0'))[0]) == ('no_submitted_backbuffer_draw', True)
    rerecorded = second.replace('event=submit seq=5 frame=0 list=c recording=2',
                                'event=submit seq=5 frame=0 list=c recording=3')
    assert classify(parse(rerecorded)[0]) == ('no_submitted_backbuffer_draw', True)
    for invalid in ('', body[:-40], body.replace('dropped=0','dropped=1'), body.replace('seq=5','seq=4')):
        try:
            parse(invalid)
        except ValueError:
            continue
        raise SystemExit('accepted an incomplete HUD command trace')
    def sample(i, count):
        return [dict(event='edge_result', source_frame=str(i), status='prepared_amd'),
                dict(event='present', frame=str(i), captured='1', missing='0', hr='00000000',
                     generated_total=str(count), callback_failures='0')]

    assert check_generation([sample(0, 0), sample(1, 1)], 'amd') == (0, 1)
    for field, value in [('generated_total', None), ('generated_total', '0'), ('callback_failures', '1'),
                         ('captured', '0'), ('hr', '80004005'), ('missing', '1')]:
        bad = sample(1, 1)
        if value is None:
            del bad[-1][field]
        else:
            bad[-1][field] = value
        try:
            check_generation([sample(0, 0), bad], 'amd')
        except ValueError:
            continue
        raise SystemExit(f'accepted invalid {field} evidence')
    print('HUD command trace parser self-test passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trace', nargs='?', type=Path)
    expectation = parser.add_mutually_exclusive_group()
    expectation.add_argument('--expect', choices=('fsr_continuation', 'other_submitted_list'))
    expectation.add_argument('--expect-generation', choices=('amd', 'rife'))
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.trace is None:
        parser.error('specify a trace file or --self-test')
    else:
        try:
            inspect(args.trace, args.expect, args.expect_generation)
        except (ValueError, KeyError, OSError) as exc:
            parser.exit(1, f'HUD command trace failed: {exc}\n')
