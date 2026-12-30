"""Exercise the embedded Lite library through the actual Wine packet ABI."""
import argparse
import ctypes as c
import json
import math
from pathlib import Path

import numpy as np

from cube_check import Frame, Params, digest, need, plane

OUTPUTS = [(1280,702), (1280,720), (1366,768), (1920,1080), (1920,1200), (2560,1440),
           (2560,1600), (3440,1440), (3840,2160)]
DYNAMIC = 2


def verify_layouts(f, inputs, output, call):
    """The nearest sample must select the same motion for either depth convention."""
    color, depth, motion, exposure = inputs
    height, width = output.shape[:2]
    h, w = height//2, width//2
    x = np.arange(w, dtype=np.uint32)[None, :]
    near = x % 2 == 0
    red = (x//2 % 2)*63
    motion[:h,:w,0] = np.where(near, 5/w, -5/w)
    motion[:h,:w,1] = 0

    def sequence(fmt, z, exp, inverted, wrong=False):
        if fmt == 26:
            packed = np.ndarray((h,w), np.uint32, color.base, strides=(color.strides[0],4))
            packed[:] = (red + 896) | (960 << 11) | (480 << 22)
        else:
            color[:h,:w,0] = .5 + red/128
            color[:h,:w,1:] = 1
        high = near if inverted else ~near
        if z == 44:
            depth.view(np.uint32)[:h,:w,0] = np.where(high, 0xcccccc, 0x333333)
        else:
            depth[:h,:w,0] = np.where(high, .8, .2)
        exposure.fill(1)
        if exp == 54:
            exposure.view(np.float16).flat[0] = 1
        hashes = []
        for reset in (True, False):
            f.params = Params(width=width, height=height, rw=w, rh=h, reset=reset,
                              inverted=inverted ^ wrong, mvx=1, mvy=1, jx=0 if reset else .25,
                              exposure=1, output_pitch=output.strides[0])
            f.params.pitch[:] = [a.strides[0] for a in inputs]
            f.params.format[:] = (fmt,z,34,exp)
            output.fill(np.nan)
            call(1)
            hashes.append(digest(output))
        return hashes

    reference = None
    count = 0
    for fmt in (10,26):
        for z in (44,19,41):
            for exp in (54,41,2):
                for inverted in (True,False):
                    hashes = sequence(fmt,z,exp,inverted)
                    if reference is None:
                        reference = hashes
                    need(reference == hashes, f'layout mismatch {fmt} {z} {exp} {inverted}')
                    count += 1
    need(sequence(10,44,54,False,wrong=True) != reference, 'motion insensitive to depth orientation')
    return count


def verify_exposure(draw, sizes):
    # The SDK uses exposure / preExposure for both current and reprojected
    # color. All ratios below are exact in half precision. Keep scene pixels,
    # jitter and sharpening identical across replays, including each resize.
    values = ((.5, 2.), (2., .5), (1.5, 2.))
    formats = [54, 41, 2]
    frames = 0

    def replay(fmt, gains, clear=False):
        nonlocal frames
        hashes = []
        for i, (exposure, pre) in enumerate(gains):
            hashes.append(draw(*sizes[i], dynamic=True, reset=clear or i == 0,
                               jitter=(0, .25, -.25)[i], sharp=i == 1, exp=fmt,
                               exposure_value=exposure, pre_exposure=pre))
            frames += 1
        return hashes

    reference = replay(41, [(e / pre, 1.) for e, pre in values])
    for fmt in formats:
        need(replay(fmt, values) == reference, f'wrong exposure or history gain for DXGI {fmt}')
    fixed_exposure = replay(41, [(.75, pre) for _, pre in values[:2]])
    fixed_pre = replay(41, [(e, 1.) for e, _ in values[:2]])
    reset = replay(41, values[:2], clear=True)
    need(all(len({a,b,c}) == 3 for a, b, c in zip(fixed_exposure, reference, fixed_pre)),
         'DRS insensitive to exposure or preExposure')
    need(reset[0] == reference[0] and reset[1] != reference[1], 'no exposure history across DRS')
    return dict(frames=frames, formats=formats, equivalent_gain=True,
                sensitive_to=['exposure', 'preExposure', 'history'])


def verify(library, outputs=OUTPUTS):
    lib = c.CDLL(str(library.resolve()))
    invoke = (c.CFUNCTYPE(c.c_int32, c.POINTER(Frame))*1).in_dll(lib, '__wine_unix_call_funcs')[0]
    need(c.sizeof(Frame) == 496 and Frame.inputs.offset == 136, 'frame ABI')
    results = {}
    for width, height in outputs:
        f = Frame(version=1, size=c.sizeof(Frame), max_width=width, max_height=height)
        f.params.sharpen = 0x57464d31
        color = plane(width, height, 4, np.float16)
        depth = plane(width, height, 1, np.float32)
        motion = plane(width, height, 2, np.float16)
        exposure = plane(1, 1, 4, np.float32)
        output = plane(width, height, 4, np.float16)
        inputs = color, depth, motion, exposure
        f.inputs[:] = [a.ctypes.data for a in inputs]
        f.sizes[:] = [len(a.base) for a in inputs]
        f.output, f.output_size = output.ctypes.data, len(output.base)
        key = f'{width}x{height}'

        def call(op, failure=None):
            f.op, f.completed, f.validated, f.gpu_ms = op, 0, 0, math.nan
            rc = invoke(c.byref(f))
            if failure:
                need(rc and not f.pending and not f.completed and not f.validated and
                     failure in f.error, f'{key} missing rejection {failure!r}: {f.error!r}')
                return
            need(not rc and f.completed and not f.pending, f'{key} op={op}: {f.error!r}')
            if op == 1:
                need(f.validated and math.isfinite(f.gpu_ms) and f.gpu_ms > 0, 'GPU incomplete')
                f.frame += 1

        def draw(w, h, dynamic=False, reset=True, sharp=False, jitter=0, z=44, exp=54, near=True,
                 exposure_value=1., pre_exposure=1.):
            color.fill(np.nan)
            motion.fill(np.nan)
            depth.fill(np.nan)
            color[:h,:w,0] = (np.arange(w)[None,:]+.5)/w
            color[:h,:w,1] = (np.arange(h)[:,None]+.5)/h
            color[:h,:w,2:] = 1
            if z == 44:
                depth.view(np.uint32)[:h,:w] = 0xffffff if near else 0x333333
            else:
                depth[:h,:w] = 1 if near else .2
            motion[:h,:w] = 0
            if not near:
                motion[:h,:w,0] = 1.5/w
                motion[:h,:w,1] = -1.5/h
            exposure.fill(1)
            if exp == 54:
                exposure.view(np.float16).flat[0] = exposure_value
            else:
                exposure.flat[0] = exposure_value
            f.params = Params(width=width, height=height, rw=w, rh=h, reset=reset,
                              inverted=1, mvx=1, mvy=1, jx=jitter, jy=-jitter, exposure=pre_exposure,
                              sharpen=(DYNAMIC if dynamic else 0) | int(sharp),
                              padding=.5 if sharp else 0, output_pitch=output.strides[0])
            f.params.pitch[:] = [a.strides[0] for a in inputs]
            f.params.format[:] = (10,z,34,exp)
            output.fill(np.nan)
            call(1)
            result = digest(output)
            # Check right and bottom edges even on a partial final Metal tile.
            need(output[:,-1,0].mean(dtype=np.float32) > .91 and
                 output[-1,:,1].mean(dtype=np.float32) > .91, key+' bad edges')
            return result

        call(0)
        try:
            need(f.params.sharpen == 0x57464d32 and f.params.format[2] == 0x57464c33,
                 'missing pinned buffer or variable resolution support')
            perf = width//2, height//2
            mid = round(width*.437), round(height*.437)
            high = round(width*.631), round(height*.631)
            first = draw(*perf)
            need(first == draw(*perf, z=41, exp=41) == draw(*perf, z=19, exp=54),
                 key+' incompatible depth/exposure conversions')
            need(draw(*perf, sharp=True) != first, key+' RCAS inactive')
            for n,d in ((2,3), (10,17), (1,3)):
                draw(width*n//d, height*n//d, sharp=True)
            def series():
                return (draw(*perf, dynamic=True, z=19, exp=2),
                        draw(*mid, dynamic=True, reset=False, jitter=.25, z=19, exp=2),
                        draw(*high, dynamic=True, reset=False, jitter=-.25, z=19, exp=2),
                        draw(*perf, dynamic=True, reset=False, jitter=.125, z=19, exp=2))
            sequence = series()
            need(sequence[0] == first and series() == sequence, key+' DRS reset mismatch')
            need(sequence[1] != draw(*mid, dynamic=True, jitter=.25, z=19, exp=2),
                 key+' lost history on resize')
            # A stale D24 texel beyond a shrinking viewport wins the reversed-Z
            # test and selects a zero motion vector. Compare with an exact view.
            def edge(z):
                draw(*high, dynamic=True, z=z)
                return draw(*perf, dynamic=True, z=z, reset=False, near=False)
            need(edge(44) == edge(41), key+' stale depth outside viewport')
            draw(*perf, dynamic=True)
            draw(*mid, dynamic=True, reset=False)
            draw(*high, dynamic=True, reset=False, sharp=True)
            draw(width, height, dynamic=True, reset=False)
            need(draw(*perf) == first, key+' stale history after resizing')
            f.params.rw, f.params.rh = width, height
            call(1, b'Lite frame contract')  # Fixed Native AA is not an upscale.
            f.params.rw, f.params.rh = mid
            call(1, b'Lite frame contract')
            f.params.sharpen = DYNAMIC
            f.params.rw = width//4
            call(1, b'Lite frame contract')
            f.params.rw, f.params.rh = perf
            f.params.width -= 1
            call(1, b'Lite frame contract')
            f.params.width += 1
            f.params.format[2] = 0
            call(1, b'unsupported Lite formats')
            need(draw(*perf) == first, key+' failed recovery')
            # Change the display extent on the same pinned output allocation.
            # Only the logical rectangle may be overwritten.
            old_width, old_height = width, height
            width, height = width-16, height-8
            f.params.width, f.params.height = width, height
            f.params.rw, f.params.rh = width//2, height//2
            f.params.reset = 1
            output.fill(np.nan)
            call(1)
            digest(output[:height,:width])
            need(np.isnan(output[height:]).all() and np.isnan(output[:height,width:]).all(),
                 key+' write outside logical output')
            width, height = old_width, old_height
            need(draw(*perf) == first, key+' stale history after output change')
            layouts = verify_layouts(f, inputs, output, call) if (width,height)==(1280,720) else 0
            exposure_drs = verify_exposure(draw, (perf,mid,high)) if layouts else None
            results[key] = dict(frames=f.frame, dynamic=[perf,mid,high,perf], hashes=sequence,
                                rejected=5, history=True, sharpening=True, output_resize=True,
                                depth_edges=True, layouts=layouts, exposure_drs=exposure_drs)
        finally:
            call(2)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path)
    print(json.dumps(verify(parser.parse_args().library), indent=2))
