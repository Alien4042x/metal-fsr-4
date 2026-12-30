"""Verify an FG triplet and report exact black or repeated RGB pixels before presentation."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


FRAMES = ('previous', 'generated', 'current')
# DXGI_FORMAT values for RGBA8 / BGRA8 (including sRGB), RGB10A2 and RGBA16F.
PIXEL_BYTES = {28: 4, 29: 4, 87: 4, 91: 4, 24: 4, 10: 8}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unique_fields(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs), 'duplicate metadata field')
    return data


def supported_display(width, height):
    return 1280 <= width <= 3840 and 720 <= height <= 2160 and not ((width | height) & 1)


def read_metadata(folder):
    data = json.loads((folder / 'triplet.json').read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
    fields = ('version', 'width', 'height', 'format', 'transfer', 'row_bytes',
              'previous_id', 'generated_id', 'current_id')
    check(isinstance(data, dict) and all(type(data.get(k)) is int for k in fields),
          'missing or non-integer metadata')
    check(data['version'] == 1 and supported_display(data['width'], data['height']), 'unexpected version or size')
    check(0 <= data['previous_id'] < data['current_id'] < 2**64 - 1
          and data['previous_id'] + 1 == data['current_id'] == data['generated_id'],
          'incorrect frame IDs')
    check(data['format'] in PIXEL_BYTES and data['transfer'] in (0, 1, 2), 'unsupported format or transfer')
    check(data['row_bytes'] == data['width'] * PIXEL_BYTES[data['format']], 'incorrect packed row size')
    return data


def read_rgb(folder, name, data):
    path = folder / (name + '.raw')
    size = data['height'] * data['row_bytes']
    with path.open('rb') as f:
        raw = f.read(size + 1)
    check(len(raw) == size, f'incorrect byte count for {name}')
    check(hashlib.sha256(raw).hexdigest() == data.get(name + '_sha256'), f'SHA-256 mismatch for {name}')
    # Compare only RGB. An opaque black pixel is not all-zero in memory.
    if data['format'] == 10:
        rgb = np.frombuffer(raw, '<f2').reshape(-1, 4)[:, :3]
        check(np.isfinite(rgb).all(), f'non-finite RGB values in {name}')
        return rgb
    mask = 0x3fffffff if data['format'] == 24 else 0xffffff
    return (np.frombuffer(raw, '<u4') & mask).reshape(-1, 1)


def verify(folder):
    data = read_metadata(folder)
    rgb = {name: read_rgb(folder, name, data) for name in FRAMES}
    # Older captures have only the three presented images. New captures
    # may provide both pre-UI inputs. Never compare a partial pair.
    clean = {}
    for frame in ('previous', 'current'):
        name = 'clean_' + frame
        if data.get(name + '_sha256') or (folder / (name + '.raw')).exists():
            clean[frame] = read_rgb(folder, name, data)
    check(len(clean) != 1, 'incomplete pre-UI pair')
    ui_delta = {k: int(np.count_nonzero(np.any(rgb[k] != image, axis=1)))
                for k, image in clean.items()}
    black = {name: np.all(image == 0, axis=1) for name, image in rgb.items()}
    pairs = [('previous', 'current'), ('previous', 'generated'), ('generated', 'current')]
    changed = {a + '_to_' + b: int(np.count_nonzero(np.any(rgb[a] != rgb[b], axis=1))) for a, b in pairs}
    # Same screen coordinates only. These counts do not account for motion or occlusion.
    new_black = black['generated'] & ~black['previous'] & ~black['current']
    return dict(metadata=data, pre_ui_changed_rgb_pixels=ui_delta or None,
                black_pixels={k: int(x.sum()) for k, x in black.items()},
                black_only_in_generated=int(new_black.sum()), changed_rgb_pixels=changed,
                all_black=[k for k, x in black.items() if x.all()],
                identical_rgb=[pair for pair, count in changed.items() if count == 0])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.folder), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
