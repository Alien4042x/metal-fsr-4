#!/usr/bin/env python3
"""Check the frame, inference and HUD evidence from a Cube profile probe."""

import argparse
import csv
import re
import statistics
from pathlib import Path


PROFILES = ('balanced', 'quality', 'performance', 'balanced', 'performance', 'quality', 'balanced')
RATIOS = {'balanced': (10, 17), 'quality': (2, 3), 'performance': (1, 2)}
FRAMES_PER_PROFILE = 6


def profile_blocks(log):
    begin = list(re.finditer(r'(?m)^PROFILE_PROBE_BEGIN phase=(\d+) name=(\w+) frame=(\d+)', log))
    end = list(re.finditer(r'(?m)^PROFILE_PROBE_END phase=(\d+) name=(\w+) frames=(\d+)', log))
    if len(begin) != len(PROFILES) or len(end) != len(PROFILES):
        raise ValueError(f'expected {len(PROFILES)} phases, saw {len(begin)} starts and {len(end)} finishes')
    for phase, (name, start, finish) in enumerate(zip(PROFILES, begin, end, strict=True)):
        if start.groups() != (str(phase), name, str(phase * FRAMES_PER_PROFILE)) or finish.groups() != (
            str(phase), name, str(FRAMES_PER_PROFILE)
        ):
            raise ValueError(f'wrong phase order or frame count for phase {phase}')
        if start.end() >= finish.start() or (phase and begin[phase].start() <= end[phase - 1].end()):
            raise ValueError(f'overlapping phase markers at phase {phase}')
        yield name, log[start.end():finish.start()]


def rgba_tga(path):
    data = path.read_bytes()
    if len(data) < 18 or data[0] != 0 or data[1] != 0 or data[2] != 2 or data[16:18] != b'\x20\x28':
        raise ValueError(f'expected a top-left 32-bit uncompressed TGA: {path.name}')
    width = int.from_bytes(data[12:14], 'little')
    height = int.from_bytes(data[14:16], 'little')
    if not width or not height or len(data) != 18 + width * height * 4:
        raise ValueError(f'incomplete TGA: {path.name}')
    return width, height, memoryview(data)[18:]


def menu_bounds(width, height):
    return int(width * .70), int(width * .97), int(height * .10), int(height * .82)


def check_menu(path, width, height, phase):
    w, h, clean = rgba_tga(path / f'profile-{phase}-clean.tga')
    fw, fh, full = rgba_tga(path / f'profile-{phase}-present.tga')
    if (w, h) != (width, height) or (fw, fh) != (width, height):
        raise ValueError(f'wrong capture size in phase {phase}')
    left, right, top, bottom = menu_bounds(width, height)
    changed = 0
    stride = width * 4
    for y in range(height):
        offset = y * stride
        before, after = clean[offset:offset + stride], full[offset:offset + stride]
        if not top <= y < bottom:
            if before != after:
                raise ValueError(f'background pixels differ in phase {phase}, row {y}')
            continue
        if before[:4 * left] != after[:4 * left] or before[4 * right:] != after[4 * right:]:
            raise ValueError(f'pixels outside menu differ in phase {phase}, row {y}')
        changed += sum(before[i:i + 3] != after[i:i + 3] for i in range(4 * left, 4 * right, 4))
    if not changed or clean[0:3].tobytes() == b'\0\0\0':
        raise ValueError(f'missing HUD difference or black scene in phase {phase}')
    return changed


def check_generated_hud(path, width, height, phases):
    left, right, top, bottom = menu_bounds(width, height)
    stride = width * 4
    low_contrast = 0
    maximum_error = 0
    for phase in phases:
        w, h, full = rgba_tga(path / f'profile-{phase}-present.tga')
        gw, gh, generated = rgba_tga(path / f'profile-{phase}-generated.tga')
        cw, ch, clean = rgba_tga(path / f'profile-{phase}-clean.tga')
        if (w, h) != (width, height) or (gw, gh) != (width, height) or (cw, ch) != (width, height):
            raise ValueError(f'wrong generated size in phase {phase}')
        distinct_scene = False
        for y in range(height):
            offset = y * stride
            actual, real = generated[offset:offset + stride], full[offset:offset + stride]
            if top <= y < bottom:
                scene = clean[offset:offset + stride]
                for x in range(4 * left, 4 * right, 4):
                    if actual[x:x+4] == real[x:x+4]:
                        continue
                    # The synthetic panel is one code value away from its solid
                    # background. The compositor intentionally filters it out.
                    source_gap = max(abs(real[x+c] - scene[x+c]) for c in range(4))
                    error = max(abs(real[x+c] - actual[x+c]) for c in range(4))
                    if source_gap > 1 or error > 2:
                        raise ValueError(f'generated HUD differs in phase {phase}, pixel {x//4},{y}, error={error}')
                    low_contrast += 1
                    maximum_error = max(maximum_error, error)
                distinct_scene |= actual[:4 * left] != real[:4 * left] or actual[4 * right:] != real[4 * right:]
            else:
                distinct_scene |= actual != real
        if not distinct_scene:
            raise ValueError(f'generated frame duplicates the real frame in phase {phase}')
    total = (right-left) * (bottom-top) * len(phases)
    print(f'Generated HUD: {total-low_contrast} exact pixels, {low_contrast} low-contrast pixels '
          f'with maximum error {maximum_error}/255, distinct interpolated scene in {len(phases)} samples.')


def check_native_frames(block, description, preceding=0):
    executed = re.findall(r'(?m)^DLL_NATIVE_FRAME frame=(\d+) gpu_ms=', block)
    if [int(frame) for frame in executed] != list(range(preceding + 1, preceding + FRAMES_PER_PROFILE + 1)):
        raise ValueError(f'{description}: incomplete native Metal executions {executed}')


def check_scene_frames(frames, phase, description, keep_context=False):
    for offset in range(FRAMES_PER_PROFILE):
        index = phase * FRAMES_PER_PROFILE + offset
        dispatched = offset + 1 + ((phase - len(PROFILES) + 1) * FRAMES_PER_PROFILE if keep_context else 0)
        row = frames[index]
        if (row['frame'], row['backend'], row['fsr4_dispatches'], row['original_dispatches'],
            row['reset'], row['outstanding'], row['menu_open']) != (
                str(index), '4', str(dispatched), '0', str(int(offset == 0 and not keep_context)), '0', '1'
            ):
            raise ValueError(f'{description}: wrong FSR, reset or HUD state on frame {index}')


def check_rife(block, path, width, height, phase, description):
    failure = re.search(r'(?m)^(RIFE_SPLIT_(?:DROP|RECOVER)|RIFE_FG_FAIL|RIFE_RECORD_REJECT)\b[^\r\n]*', block)
    if failure:
        raise ValueError(f'{description}: {failure.group(0)}')
    if len(re.findall(r'(?m)^RIFE_FG_PRIME ', block)) != 1:
        raise ValueError(f'{description}: expected one RIFE history reset')
    pairs = re.findall(r'(?m)^RIFE_D3D12_PAIR first=(\d+) second=(\d+) completed=1', block)
    if len(pairs) != FRAMES_PER_PROFILE - 1 or any(int(b) != int(a) + 1 for a, b in pairs):
        raise ValueError(f'{description}: expected five completed adjacent pairs, saw {pairs}')
    saved = re.findall(r'(?m)^RIFE_GAME_CAPTURE frame=(\d+) size=(\d+)x(\d+) clean=1 present=1', block)
    if len(saved) != 1 or saved[0][1:] != (str(width), str(height)):
        raise ValueError(f'{description}: missing same-frame HUD comparison')
    return len(pairs), check_menu(path, width, height, phase)


def toggle_blocks(log):
    starts = list(re.finditer(r'(?m)^PROFILE_TOGGLE_BEGIN enabled=(\d+) frame=(\d+)', log))
    stops = list(re.finditer(r'(?m)^PROFILE_TOGGLE_END enabled=(\d+) frame=(\d+)', log))
    if len(starts) != 2 or len(stops) != 2:
        raise ValueError('expected one RIFE disable and one re-enable phase')
    last_start = log.rfind('\nPROFILE_PROBE_END ')
    for enabled, (start, stop) in enumerate(zip(starts, stops, strict=True)):
        first_frame = (len(PROFILES) + enabled) * FRAMES_PER_PROFILE
        if (start.groups() != (str(enabled), str(first_frame)) or
                stop.groups() != (str(enabled), str(first_frame + FRAMES_PER_PROFILE)) or
                not last_start < start.start() < stop.start()):
            raise ValueError(f'wrong order or frame count for RIFE enabled={enabled}')
        last_start = stop.start()
        yield log[start.end():stop.start()]


def check_native_rife_summary(log, total_pairs):
    native = re.findall(r'(?m)^RIFE_PATH_SUMMARY pairs=(\d+) inferred=(\d+).*?model_calls=(\d+)', log)
    if not native or tuple(sum(int(row[i]) for row in native) for i in range(3)) != (total_pairs,) * 3:
        raise ValueError(f'native RIFE counters do not match the GPU pairs: {native}')


def check_transfer(log, transfer, total_pairs):
    mode = 'texture' if transfer == 'texture' else 'linear'
    summary = re.findall(r'(?m)^RIFE_TRANSFER_SUMMARY mode=(\w+) parity=(\d+) distinct=(\d+)', log)
    parity = total_pairs if transfer == 'parity' else 0
    if len(summary) != 1 or summary[0][:2] != (mode, str(parity)):
        raise ValueError(f'wrong native transfer or parity counters: {summary}')
    if transfer == 'parity' and not (0 < int(summary[0][2]) <= parity):
        raise ValueError('the verified linear path produced no output distinct from both real frames')
    timing = re.findall(r'(?m)^RIFE_TRANSFER_PAIR first=(\d+) second=(\d+) mode=(\w+) '
                        r'upload_ms=([\d.]+) graph_ms=([\d.]+) download_ms=([\d.]+)', log)
    if len(timing) != total_pairs or any(row[2] != mode or int(row[1]) != int(row[0]) + 1 for row in timing):
        raise ValueError(f'incomplete transfer timings for {mode}: {len(timing)} of {total_pairs}')
    if transfer == 'parity':
        print(f'Transfer parity: {parity} exact RGBA/BGRA comparisons, {summary[0][2]} distinct interpolated images.')
        paired = re.findall(r'(?m)^RIFE_TRANSFER_AB pair=(\d+) first=(\w+) texture_ms=([\d.]+) '
                            r'linear_ms=([\d.]+) texture_graph_ms=([\d.]+) linear_graph_ms=([\d.]+)', log)
        if paired:
            if len(paired) != total_pairs or any(
                row[:2] != (timing[i][1], ('linear', 'texture')[i % 2]) for i, row in enumerate(paired)
            ):
                raise ValueError('incomplete or out-of-order paired transfer timings')
            warm = [(order, *map(float, values)) for _, order, *values in paired[1:]]
            texture = statistics.median(row[1] for row in warm)
            linear = statistics.median(row[2] for row in warm)
            savings = statistics.median(row[1] - row[2] for row in warm)
            end_to_end = statistics.median(row[1] + row[3] - row[2] - row[4] for row in warm)
            print(f'Paired transfer after first inference: texture={texture:.2f} ms  linear={linear:.2f} ms  '
                  f'median saved={savings:.2f} ms  transfer plus graph saved={end_to_end:.2f} ms')
    times = [tuple(float(value) for value in row[3:]) for row in timing[1:]]
    io = statistics.median(upload + download for upload, graph, download in times)
    graph = statistics.median(graph for upload, graph, download in times)
    total = statistics.median(sum(row) for row in times)
    print(f'{mode} after first inference: median transfer={io:.2f} ms  graph={graph:.2f} ms  combined={total:.2f} ms')


def inspect(path, width, height, shared_queue=False, toggle_rife=False, rife_scale=None, transfer=None):
    log = (path / 'game.log').read_text(errors='replace')
    expected_frames = (len(PROFILES) + 2 * toggle_rife) * FRAMES_PER_PROFILE
    if not re.search(rf'(?m)^PASS direct_ffx_cube frames={expected_frames}\b', log):
        raise ValueError('the scene did not finish all profile transitions')
    with (path / 'frames.csv').open(newline='') as csv_file:
        frames = list(csv.DictReader(csv_file))
    if len(frames) != expected_frames:
        raise ValueError(f'expected {expected_frames} real frames, saw {len(frames)}')
    if rife_scale:
        ready = re.findall(r'(?m)^RIFE_FG_READY .*?internal=(\d+)x(\d+) .*?scale=(\d+)\b', log)
        if ready != [(str(width // rife_scale), str(height // rife_scale), str(rife_scale))]:
            raise ValueError(f'wrong RIFE model dimensions or scale: {ready}')
    if shared_queue:
        for marker in ('FG_QUEUE_OBSERVER owner=dxgi mode=rife', 'FG_QUEUE_OBSERVER bound=metal_fsr4'):
            if log.count(marker) != 1:
                raise ValueError(f'expected one shared-queue installation and binding: {marker}')

    total_pairs = 0
    for phase, (name, block) in enumerate(profile_blocks(log)):
        numerator, denominator = RATIOS[name]
        expected_width = (width * numerator + denominator // 2) // denominator
        expected_height = (height * numerator + denominator // 2) // denominator
        context = re.findall(r'(?m)^FG_GAME_CONTEXT .*?render=(\d+)x(\d+).*?generation=rife\b', block)
        if context != [(str(expected_width), str(expected_height))]:
            raise ValueError(f'{name} phase {phase}: unexpected RIFE context {context}')
        models = re.findall(r'(?m)^NATIVE_MODEL_PRESET .*?variant=v07_i8_(\w+) render=(\d+)x(\d+)', block)
        if models != [(name, str(expected_width), str(expected_height))]:
            raise ValueError(f'{name} phase {phase}: unexpected Metal model {models}')
        description = f'{name} phase {phase}'
        if shared_queue and block.count('FSR_QUEUE_OBSERVER owner=dxgi') != 1:
            raise ValueError(f'{description}: FSR did not reuse the DXGI queue observer')
        check_native_frames(block, description)
        pairs, changed = check_rife(block, path, width, height, phase, description)
        check_scene_frames(frames, phase, description)
        print(f'{phase + 1}. {name:11} {expected_width}x{expected_height} '
              f'FSR 4={FRAMES_PER_PROFILE}  RIFE={pairs}  changed HUD={changed} px')
        total_pairs += pairs

    hud_samples = len(PROFILES)
    if toggle_rife:
        for enabled, block in enumerate(toggle_blocks(log)):
            phase = len(PROFILES) + enabled
            description = f'RIFE {"re-enabled" if enabled else "disabled"}'
            if 'FG_GAME_CONTEXT ' in block or 'NATIVE_MODEL_PRESET ' in block:
                raise ValueError(f'{description}: the scene changed graphics context')
            check_native_frames(block, description, (enabled + 1) * FRAMES_PER_PROFILE)
            check_scene_frames(frames, phase, description, keep_context=True)
            if enabled:
                pairs, changed = check_rife(block, path, width, height, phase, description)
                total_pairs += pairs
                hud_samples += 1
                print(f'{description}: FSR 4={FRAMES_PER_PROFILE}  RIFE={pairs}  changed HUD={changed} px')
            else:
                if re.search(r'(?m)^RIFE_(?:D3D12_PAIR|FG_PRIME|FG_PAIR|GAME_CAPTURE) ', block):
                    raise ValueError(f'{description}: unexpected generation or capture')
                previous = frames[phase * FRAMES_PER_PROFILE - 1]['generated_callbacks']
                after = frames[(phase + 1) * FRAMES_PER_PROFILE - 1]['generated_callbacks']
                if previous != after:
                    raise ValueError(f'{description}: presentation counted generated frames {previous} -> {after}')
                print(f'{description}: FSR 4={FRAMES_PER_PROFILE}  RIFE=0')

    check_native_rife_summary(log, total_pairs)
    if transfer:
        check_transfer(log, transfer, total_pairs)
    print(f'PASS: {expected_frames} Metal FSR frames, {total_pairs} AI-generated frames, '
          f'zero changed pixels outside menu in {hud_samples} phases.')
    return total_pairs


def check_gpu_transfer(log, total_pairs):
    rows = re.findall(r'(?m)^RIFE_D3D12_TRANSFER pair=(\d+) readback_ms=([\d.]+) hud_ms=([\d.]+)', log)
    if len(rows) != total_pairs or len({row[0] for row in rows}) != total_pairs:
        unavailable = re.findall(r'(?m)^RIFE_D3D12_TRANSFER unavailable=(\w+)', log)
        raise ValueError(f'GPU timestamp data incomplete ({len(rows)}/{total_pairs}): {sorted(set(unavailable))}')
    readback = statistics.median(float(row[1]) for row in rows)
    hud = statistics.median(float(row[2]) for row in rows)
    print(f'D3D12 GPU median: two input readbacks={readback:.2f} ms  HUD composition and copies={hud:.2f} ms')


def check_boundary_counts(log, layout, explicit, queue=False):
    header = re.findall(r'(?m)^HUD_BOUNDARY_PROBE_BEGIN layout=([a-z-]+) explicit=(\d+)\b', log)
    if header != [(layout, str(int(explicit)))]:
        raise ValueError(f'wrong HUD probe configuration: {header}')
    frames = FRAMES_PER_PROFILE
    captured = explicit or (queue and layout == 'separate-list')
    expected = (str(frames if captured else 0), str(0 if captured else frames), str(frames if captured else 0))
    counts = re.findall(r'(?m)^HUD_BOUNDARY_PROBE_STATS captured=(\d+) missing=(\d+) generated=(\d+)\b', log)
    if counts != [expected]:
        raise ValueError(f'expected capture, missing and generation counters {expected}, saw {counts}')
    return expected


def check_boundary(path, width, height, layout, explicit, transfer=None, queue=False):
    log = (path / 'game.log').read_text(errors='replace')
    if not re.search(rf'(?m)^PASS direct_ffx_cube frames={FRAMES_PER_PROFILE}\b', log):
        raise ValueError('the HUD boundary probe did not render all frames')
    captured, missing, generated = check_boundary_counts(log, layout, explicit, queue)
    check_native_frames(log, layout)
    with (path / 'frames.csv').open(newline='') as csv_file:
        frames = list(csv.DictReader(csv_file))
    if len(frames) != FRAMES_PER_PROFILE:
        raise ValueError(f'wrong number of scene frames: {len(frames)}')
    check_scene_frames(frames, 0, layout)
    raw = (path / 'boundary-scene-rgba8.bin').read_bytes()
    if len(raw) != width * height * 4:
        raise ValueError('incomplete presented scene')
    at = (int(height * .445) * width + int(width * .85)) * 4
    if not (raw[at] in (127, 128) and raw[at+1:at+4] == bytes((204, 255, 255)) and any(raw[:3])):
        raise ValueError('the frame did not render the known HUD accent over the visible scene')
    hud_path = path / 'hud.tga'
    if layout == 'fullscreen':
        w, h, hud = rgba_tga(hud_path)
        if (w, h) != (width, height) or hud[3] != 0 or hud[at+3] != 255:
            raise ValueError('named HUD texture lost its transparent background or opaque accent')
        print('Named HUD texture observed on the FSR continuation, with its alpha intact.')
    elif hud_path.exists():
        raise ValueError('FSR continuation unexpectedly recorded the HUD texture on the other command list')
    else:
        print('HUD is visible in the final frame. Its render-target transition is on the second command list.')

    if explicit or (queue and layout == 'separate-list'):
        if queue:
            if not re.search(r'(?m)^FG_HUDLESS_CAPTURE count=1 .*boundary=next_queue_list(?: |$)', log):
                raise ValueError('the adapter did not use the queue boundary')
        count, changed = check_rife(log, path, width, height, 0, layout)
        check_native_rife_summary(log, count)
        if transfer:
            check_transfer(log, transfer, count)
        check_generated_hud(path, width, height, [0])
        print(f'PASS {layout}: {captured} clean captures, {count} inferred frames, {changed} changed HUD pixels.')
    else:
        if 'RIFE_D3D12_PAIR ' in log or 'RIFE_GAME_CAPTURE ' in log or 'RIFE_PATH_SUMMARY ' in log:
            raise ValueError('RIFE ran without a proven HUD-less image')
        if 'FG_GAME_FALLBACK reason=missing_hudless_capture' not in log:
            raise ValueError('missing fallback reason')
        print(f'PASS {layout}: reproduced missing_hudless_capture on {missing} frames, {generated} generated.')


def self_test():
    sample = ''.join(f'PROFILE_PROBE_BEGIN phase={i} name={name} frame={i * FRAMES_PER_PROFILE}\n'
                     f'data\nPROFILE_PROBE_END phase={i} name={name} frames={FRAMES_PER_PROFILE}\n'
                     for i, name in enumerate(PROFILES))
    assert [name for name, _ in profile_blocks(sample)] == list(PROFILES)
    for bad in ('', sample.replace('frames=6', 'frames=0'), sample + sample, sample.replace('frame=0', 'frame=1')):
        try:
            list(profile_blocks(bad))
        except ValueError:
            continue
        raise SystemExit('the verifier accepted invalid phase evidence')
    first = len(PROFILES) * FRAMES_PER_PROFILE
    toggle = ''.join(f'PROFILE_TOGGLE_BEGIN enabled={enabled} frame={first + enabled * FRAMES_PER_PROFILE}\n'
                     f'{enabled}\nPROFILE_TOGGLE_END enabled={enabled} '
                     f'frame={first + (enabled + 1) * FRAMES_PER_PROFILE}\n'
                     for enabled in (0, 1))
    assert [block.strip() for block in toggle_blocks(sample + toggle)] == ['0', '1']
    for bad in ('', toggle * 2, toggle.replace('enabled=0', 'enabled=1'),
                toggle.replace(f'frame={first}', f'frame={first + 1}')):
        try:
            list(toggle_blocks(sample + bad))
        except ValueError:
            continue
        raise SystemExit('the verifier accepted invalid toggle evidence')
    negative = ('HUD_BOUNDARY_PROBE_BEGIN layout=fullscreen explicit=0\n'
                'HUD_BOUNDARY_PROBE_STATS captured=0 missing=6 generated=0\n')
    assert check_boundary_counts(negative, 'fullscreen', False) == ('0', '6', '0')
    for bad in (negative.splitlines()[0], negative.replace('missing=6', 'missing=0'), negative + negative):
        try:
            check_boundary_counts(bad, 'fullscreen', False)
        except ValueError:
            continue
        raise SystemExit('the verifier accepted invalid missing HUD evidence')
    print('Profile evidence parser self-test passed.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', nargs='?', type=Path)
    parser.add_argument('--width', type=int, default=256)
    parser.add_argument('--height', type=int, default=192)
    parser.add_argument('--shared-queue', action='store_true')
    parser.add_argument('--toggle-rife', action='store_true')
    parser.add_argument('--rife-scale', type=int, choices=(1, 2, 4, 8))
    parser.add_argument('--transfer', choices=('texture', 'linear', 'parity'))
    parser.add_argument('--gpu-transfer-timing', action='store_true')
    parser.add_argument('--verify-generated-hud', action='store_true')
    parser.add_argument('--hud-boundary', choices=('fullscreen', 'separate-list'))
    parser.add_argument('--explicit-hud-boundary', action='store_true')
    parser.add_argument('--queue-hud-boundary', action='store_true')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.results is None:
        parser.error('specify the results directory or --self-test')
    else:
        try:
            if args.hud_boundary:
                check_boundary(args.results, args.width, args.height, args.hud_boundary, args.explicit_hud_boundary, args.transfer, args.queue_hud_boundary)
                raise SystemExit(0)
            pairs = inspect(args.results, args.width, args.height, args.shared_queue, args.toggle_rife,
                            args.rife_scale, args.transfer)
            if args.gpu_transfer_timing:
                check_gpu_transfer((args.results / 'game.log').read_text(errors='replace'), pairs)
            if args.verify_generated_hud:
                phases = list(range(len(PROFILES)))
                if args.toggle_rife:
                    phases.append(len(PROFILES) + 1)
                check_generated_hud(args.results, args.width, args.height, phases)
        except (ValueError, KeyError, OSError) as exc:
            parser.exit(1, f'Profile probe failed: {exc}\n')
