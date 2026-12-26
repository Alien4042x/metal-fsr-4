"""Compare native FSR4 RGBA16F outputs at 3440x1440, with 720p inference."""
import argparse
import ctypes as c
from hashlib import sha256
import json
import math
import mmap
import os
from pathlib import Path
import statistics
import subprocess
import sys

import numpy as np

PROBE = Path(__file__).resolve().parents[4] / '.local/hud-probe'
W, H = 3440, 1440
MODES = {'performance': (1720, 720), 'balanced': (2024, 847), 'quality': (2293, 960),
         'ultraperf': (1146, 480)}
JITTER = ((0, 0), (-.25, .167), (.25, -.389), (-.375, -.056), (.125, .278))


class Params(c.Structure):
    _fields_ = [(name, c.c_uint32) for name in ('width', 'height', 'rw', 'rh')]
    _fields_ += [(name, c.c_float) for name in ('jx', 'jy', 'mvx', 'mvy')]
    _fields_ += [(name, c.c_uint32) for name in ('reset', 'inverted', 'jittered', 'sharpen')]
    _fields_ += [(name, c.c_float) for name in ('cx', 'cy', 'exposure', 'padding')]
    _fields_ += [('pitch', c.c_uint32 * 4), ('format', c.c_uint32 * 4), ('output_pitch', c.c_uint32)]


class Frame(c.Structure):
    _fields_ = [(name, c.c_uint32) for name in ('version', 'size', 'op', 'pending', 'max_width',
                                              'max_height', 'frame', 'completed')]
    _fields_ += [('params', Params), ('inputs', c.c_uint64 * 4), ('sizes', c.c_uint64 * 4),
                 ('output', c.c_uint64), ('output_size', c.c_uint64), ('gpu_ms', c.c_double),
                 ('live_bytes', c.c_uint64), ('validated', c.c_uint32), ('error', c.c_char * 256)]


def plane(w, h, channels, dtype):
    size = np.dtype(dtype).itemsize
    pitch = (w * channels * size + 255) & ~255
    page = mmap.PAGESIZE
    storage = mmap.mmap(-1, (pitch * h + page - 1) // page * page)
    return np.ndarray((h, w, channels), dtype, storage, strides=(pitch, channels * size, size))


def scene(f, mode, count):
    rw, rh = MODES[mode]
    color = plane(rw, rh, 4, np.float16)
    depth = plane(rw, rh, 1, np.float32)
    motion = plane(rw, rh, 2, np.float16)
    exposure = plane(1, 1, 1, np.float16)
    output = plane(W, H, 4, np.float16)
    inputs = (color, depth, motion, exposure)
    f.inputs[:] = [a.ctypes.data for a in inputs]
    f.sizes[:] = [len(a.base) for a in inputs]
    f.output, f.output_size = output.ctypes.data, len(output.base)
    x = np.arange(rw, dtype=np.int32)[None, :]
    y = np.arange(rh, dtype=np.int32)[:, None]
    color[..., 3] = 1
    exposure.fill(1.25)
    for i in range(count):
        # Replay the second input without history, with exactly the same jitter and RCAS.
        t = 1 if i == count - 1 else i
        jx, jy = JITTER[t % len(JITTER)]
        px, py = JITTER[(t - 1) % len(JITTER)]
        inverted = mode != 'balanced'
        f.params = Params(width=W, height=H, rw=rw, rh=rh, jx=jx, jy=jy,
                          mvx=1 / rw, mvy=1 / rh, reset=i in (0, count - 1),
                          inverted=inverted, jittered=t % 2, sharpen=t % 2,
                          cx=(px - jx) / rw, cy=(py - jy) / rh,
                          exposure=1, padding=.5 + .125 * (t % 4), output_pitch=output.strides[0])
        f.params.pitch[:] = [a.strides[0] for a in inputs]
        f.params.format[:] = (10, 41, 34, 54)
        u = x - 3 * t
        v = y + t
        near = ((u // 61 ^ v // 47) & 1).astype(bool)
        color[..., 0] = (u & 255) * (1 / 128)
        color[..., 1] = (v & 127) * (1 / 128)
        color[..., 2] = np.where(near, 1.5, .0625)
        depth[..., 0] = np.where(near == inverted, .875, .125)
        motion[..., 0] = np.where(near, -3., .625)
        motion[..., 1] = np.where(near, 1., -.25)
        output.fill(np.nan)
        yield output


def digest(output):
    bits = output.view(np.uint16)
    if not (bits[..., 3] == 0x3c00).all() or ((bits & 0x7c00) == 0x7c00).any():
        raise ValueError('incomplete or non-finite RGBA16F')
    if bits[..., 0].min() == bits[..., 0].max():
        raise ValueError('blank or uniform red channel')
    # Exclude row padding and the unused tail of the page-aligned mapping.
    return sha256(np.ascontiguousarray(output)).hexdigest()


def run_native(lib, assets, count):
    if (c.sizeof(Params), Frame.inputs.offset, c.sizeof(Frame)) != (100, 136, 496):
        raise RuntimeError('unexpected native ABI layout')
    os.environ.update(METAL_FSR4_ASSET_ROOT=str(assets.resolve()), METAL_FSR4_NEURAL_HEIGHT='720')
    library = c.CDLL(str(lib.resolve()))
    invoke = (c.CFUNCTYPE(c.c_int32, c.POINTER(Frame)) * 1).in_dll(library, '__wine_unix_call_funcs')[0]
    f = Frame(version=1, size=c.sizeof(Frame), max_width=W, max_height=H)

    def call(op):
        f.op, f.completed, f.validated, f.gpu_ms = op, 0, 0, math.nan
        rc = invoke(c.byref(f))
        if rc or not f.completed or f.pending:
            raise RuntimeError(f'op={op} frame={f.frame} rc={rc} {f.error!r}')

    results = {}
    call(0)
    try:
        for mode in MODES:
            hashes, times = [], []
            for output in scene(f, mode, count):
                call(1)
                if not f.validated or not math.isfinite(f.gpu_ms) or f.gpu_ms <= 0:
                    raise RuntimeError(f'frame {f.frame} validation or GPU timing failed')
                hashes.append(digest(output))
                times.append(f.gpu_ms)
                f.frame += 1
            if hashes[1] == hashes[-1]:
                raise RuntimeError(f'{mode} no observable history effect')
            results[mode] = dict(sha256=hashes, gpu_ms=times, history_median_ms=statistics.median(times[1:-1]))
    finally:
        call(2)
    return results


def worker(lib, assets, count):
    # Both the asset root and the active Metal context are process-local singletons.
    cmd = [sys.executable, '-B', __file__, '--worker', str(lib), str(assets), '--frames', str(count)]
    log = subprocess.check_output(cmd, text=True)
    records = [line.removeprefix('TEMPORAL_RESULT ') for line in log.splitlines()
               if line.startswith('TEMPORAL_RESULT ')]
    if len(records) != 1 or 'NATIVE_NEURAL_CAP source=3440x1440 neural=1720x720' not in log:
        raise RuntimeError(f'{lib} missing result or neural cap evidence')
    return json.loads(records[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='+')
    parser.add_argument('--frames', type=int, default=8, help='frames per preset, minimum 3')
    parser.add_argument('--worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.frames < 3:
        parser.error('at least 3 frames are required')
    if args.worker:
        print('TEMPORAL_RESULT', json.dumps(run_native(*args.paths, args.frames)))
        return 0
    reference = worker(PROBE / 'metal-fsr4-arm64.dylib', PROBE / '4.0.2-network', args.frames)
    report = dict(frames_per_mode=args.frames, render=MODES, reference=reference, candidates=[], ok=True)
    for path in args.paths:
        actual = worker(path / 'native.dylib', path / 'assets', args.frames)
        mismatch = {mode: [i for i in range(args.frames)
                           if reference[mode]['sha256'][i] != actual[mode]['sha256'][i]] for mode in MODES}
        report['candidates'].append(dict(path=str(path), results=actual, mismatches=mismatch))
        report['ok'] &= not any(mismatch.values())
    print('TEMPORAL_CHECK', json.dumps(report, allow_nan=False))
    return int(not report['ok'])


if __name__ == '__main__':
    sys.exit(main())
