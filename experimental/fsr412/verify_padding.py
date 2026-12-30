"""Check Lite output with extra depth and motion texels outside the viewport."""
import argparse
import ctypes as c
import json
import math
from pathlib import Path

import numpy as np

from cube_check import Frame, H, Params, W, digest, need, plane


def verify(library):
    lib = c.CDLL(str(library.resolve()))
    invoke = (c.CFUNCTYPE(c.c_int32, c.POINTER(Frame)) * 1).in_dll(lib, '__wine_unix_call_funcs')[0]
    results = {}
    for w, h in ((1147, 480), (1720, 720), (2024, 847), (2293, 960), (2024, 848), (2294, 961)):
        for packed, wide_depth in ((True, True), (False, False), (False, True)):
            f = Frame(version=1, size=c.sizeof(Frame), max_width=W, max_height=H)

            def call(op):
                f.op, f.completed, f.validated, f.gpu_ms = op, 0, 0, math.nan
                rc = invoke(c.byref(f))
                need(not rc and f.completed and not f.pending, f'{w}x{h} op {op} failed: {f.error!r}')

            color = plane(w, h, 1 if packed else 4, np.uint32 if packed else np.float16)
            x = np.arange(w)[None, :]
            if packed:
                color[..., 0] = ((x & 63) + 896) | (960 << 11) | (480 << 22)
            else:
                color[..., 0] = (x & 63) / 64
                color[..., 1:] = 1
            exposure = plane(1, 1, 4 if wide_depth else 1, np.float32 if wide_depth else np.float16)
            exposure.fill(1)
            output = plane(W, H, 4, np.float16)
            f.output, f.output_size = output.ctypes.data, len(output.base)
            hashes = []
            call(0)
            try:
                for i, (pad_x, pad_y) in enumerate(((0, 0), (1, 0), (65, 3))):
                    depth = plane(w + pad_x, h + pad_y, 1, np.float32 if wide_depth else np.uint32)
                    motion = plane(w + pad_x, h + pad_y, 2, np.float16)
                    # Poison unused columns and rows, including cases with a different pitch.
                    depth.fill(np.nan if wide_depth else 0)
                    depth[:h, :w] = 1 if wide_depth else 0xffffff
                    motion.fill(np.nan)
                    motion[:h, :w] = 0
                    inputs = color, depth, motion, exposure
                    f.frame = i
                    f.params = Params(width=W, height=H, rw=w, rh=h, mvx=1, mvy=1, reset=1,
                                      inverted=1, exposure=1, output_pitch=output.strides[0])
                    f.inputs[:] = [a.ctypes.data for a in inputs]
                    f.sizes[:] = [len(a.base) for a in inputs]
                    f.params.pitch[:] = [a.strides[0] for a in inputs]
                    f.params.format[:] = (26 if packed else 10, 19 if wide_depth else 44, 34, 2 if wide_depth else 54)
                    output.fill(np.nan)
                    call(1)
                    need(f.validated and math.isfinite(f.gpu_ms) and f.gpu_ms > 0, 'GPU incomplete')
                    hashes.append(digest(output))
                need(len(set(hashes)) == 1, f'padding affected output for {w}x{h}, packed={packed}')
                key = f'{w}x{h}-{"D32S8" if packed else "RGBA16-D32S8" if wide_depth else "D24S8"}'
                results[key] = dict(padded=hashes[0])
                # The shader sees E/P now and on the previous frame. Move the
                # same scale factor between input exposure E and pre-exposure P.
                def sequence(use_texture, force_reset):
                    frames = []
                    for j, scale in enumerate((1, 2, .5, 1)):
                        f.frame += 1
                        f.params.reset = int(j == 0 or force_reset)
                        f.params.jx, f.params.jy = ((0, 0), (-.25, .167), (.25, -.389), (-.375, -.056))[j]
                        f.params.exposure = 1 if use_texture else scale
                        exposure.fill(1 / scale if use_texture else 1)
                        motion[:h, :w, 0] = -1 / w if j else 0
                        output.fill(np.nan)
                        call(1)
                        need(f.validated and math.isfinite(f.gpu_ms) and f.gpu_ms > 0, 'GPU incomplete')
                        frames.append(digest(output))
                    return frames

                history = sequence(False, False)
                equivalent = sequence(True, False)
                discarded = sequence(False, True)
                need(history == equivalent, key + ' pre-exposure history mismatch')
                need(history[0] == discarded[0] and history[1:] != discarded[1:], key + ' missing history')
                results[key].update(history=history, reset=discarded)
                if wide_depth and not packed:
                    need(results[key] == results[f'{w}x{h}-D24S8'], key + ' depth layout mismatch')
            finally:
                call(2)
    verify_switches(invoke, results)
    return results


def verify_switches(invoke, reference):
    """Reuse the same pinned buffers through a series of fixed presets."""
    f = Frame(version=1, size=c.sizeof(Frame), max_width=W, max_height=H)
    f.params.sharpen = 0x57464D31  # wfMapRequest in the initialization packet
    need(not invoke(c.byref(f)) and f.completed, 'context initialization failed')
    try:
        need(f.params.sharpen == 0x57464D32 and f.params.format[1] == 0x57464331,
             'persistent mapping or color capability missing')
        color = plane(2294, 961, 4, np.float16)
        depth = plane(2296, 964, 1, np.float32)
        motion = plane(2296, 964, 2, np.float16)
        exposure = plane(1, 1, 4, np.float32)
        output = plane(W, H, 4, np.float16)
        exposure.fill(1)
        f.output, f.output_size = output.ctypes.data, len(output.base)
        inputs = color, depth, motion, exposure
        f.inputs[:] = [a.ctypes.data for a in inputs]
        f.sizes[:] = [len(a.base) for a in inputs]
        presets = [(2294, 961), (1720, 720), (1147, 480), (2024, 848),
                   (1147, 480), (2294, 961), (1147, 480), (1720, 720)]
        for i, (w, h) in enumerate(presets):
            packed = w == 1147
            padded_w, padded_h = (w + 3) & ~3, (h + 3) & ~3
            depth.fill(np.nan)
            motion.fill(np.nan)
            color.fill(np.nan)
            x = np.arange(w)[None, :]
            def view(buf, dtype, channels, width, alignment=256):
                pitch = (width * np.dtype(dtype).itemsize * channels + alignment - 1) & -alignment
                return np.ndarray((h, w, channels), dtype, buf.base,
                                  strides=(pitch, channels * np.dtype(dtype).itemsize, np.dtype(dtype).itemsize))
            z = view(depth, np.float32, 1, padded_w, 512)
            mv = view(motion, np.float16, 2, padded_w)
            need(z.strides[0] * padded_h <= len(depth.base), 'test depth span')
            z.fill(1)
            mv.fill(0)
            if packed:
                rgb = view(color, np.uint32, 1, w)
                rgb[..., 0] = ((x & 63) + 896) | (960 << 11) | (480 << 22)
            else:
                rgb = view(color, np.float16, 4, w)
                rgb[..., 0] = (x & 63) / 64
                rgb[..., 1:] = 1
            f.op, f.frame, f.completed, f.validated, f.gpu_ms = 1, i, 0, 0, math.nan
            f.params = Params(width=W, height=H, rw=w, rh=h, mvx=1, mvy=1, reset=1,
                              inverted=1, exposure=1, output_pitch=output.strides[0])
            f.params.pitch[:] = [a.strides[0] for a in (rgb, z, mv, exposure)]
            f.params.format[:] = (26 if packed else 10, 19, 34, 2)
            output.fill(np.nan)
            need(not invoke(c.byref(f)) and f.completed and f.validated and not f.pending and
                 math.isfinite(f.gpu_ms) and f.gpu_ms > 0, f'switch {i} failed: {f.error!r}')
            key = f'{w}x{h}-{"D32S8" if packed else "RGBA16-D32S8"}'
            need(digest(output) == reference[key]['padded'], f'output differs after switch {i} to {key}')
        # Equivalent colors in two formats must preserve history at the same
        # viewport size, including a one-frame excursion to the other format.
        index = len(presets)
        sequences = []
        for alternate in (False, True):
            hashes = []
            for j in range(5):
                packed = alternate and j in (1, 3)
                if packed:
                    rgb = view(color, np.uint32, 1, w)
                    rgb[..., 0] = ((x & 63) + 896) | (960 << 11) | (480 << 22)
                else:
                    rgb = view(color, np.float16, 4, w)
                    rgb[..., 0] = .5 + (x & 63) / 128
                    rgb[..., 1:] = 1
                f.params.pitch[0] = rgb.strides[0]
                f.params.format[0] = 26 if packed else 10
                f.params.reset = int(j == 0)
                f.params.jx = (0, -.25, .25, -.375, .125)[j]
                f.frame, f.completed, f.validated, f.gpu_ms = index, 0, 0, math.nan
                output.fill(np.nan)
                need(not invoke(c.byref(f)) and f.completed and f.validated and not f.pending and
                     math.isfinite(f.gpu_ms) and f.gpu_ms > 0, f'color switch {index} failed: {f.error!r}')
                hashes.append(digest(output))
                index += 1
            sequences.append(hashes)
        need(sequences[0] == sequences[1], 'format change affected equivalent colors')
    finally:
        f.op, f.completed = 2, 0
        need(not invoke(c.byref(f)) and f.completed, 'context cleanup failed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path, help='embedded Lite Metal library')
    print(json.dumps(verify(parser.parse_args().library), indent=2))
