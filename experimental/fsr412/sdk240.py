"""File layout used by the pinned AMD 2.4.0 upscaler and our 2160 bucket."""

import struct
import zlib


RCAS_OFFSET = 0x6A3C90

# Offsets point to FXZF records and initializer data in the official Vulkan
# PE. The graph order and dispatch geometry are pinned by our Cube reference.
NETWORKS = {
    'i8': {
        'id': 'FSR4-i8',
        'shifts': [1, 0, 1, 1, 2, 2, 2, 3, 3, 3, 2, 2, 1, 1, 0, 0, 0],
        'scratch': 83232256,
        'initializer_bytes': 131072,
        'groups': [
            [0, 16, 16], 'post', [0, 128, 2], 'post', [0, 128, 2], 'post',
            [0, 256, 4], 'post', [0, 256, 4], 'post', [0, 256, 4], 'post',
            [1, 256, 4], 'post', [1, 256, 4], 'post', [1, 256, 4], 'post',
            [1, 256, 4], 'post', [0, 256, 4], 'post', [0, 256, 4], 'post',
            [0, 128, 2], 'post', [0, 32, 32],
        ],
        'standard': (0xC269C0, (
            0xA69FB0, 0x97CAC0, 0x8F8B20, 0x726F30, 0x850AE0, 0xACD4E0, 0xADBA40,
            0x7B6390, 0xA1B5F0, 0xAC91F0, 0x995860, 0x7DE320, 0x72F7F0, 0x755A60,
            0x76AAF0, 0xA3D820, 0x87ADA0, 0x7A5E20, 0x9F4A60, 0x9D8760, 0x7142D0,
            0x885210, 0x9CF4E0, 0xA5D350, 0xB35840, 0x72F300, 0x82CA40,
        )),
        'ultra': (0xC469C0, (
            0xA69FB0, 0x97CAC0, 0x8DFCF0, 0x726F30, 0x794DB0, 0xACD4E0, 0x84F850,
            0x7B6390, 0x7AF410, 0xAC91F0, 0x937C30, 0x7DE320, 0x72F7F0, 0x755A60,
            0x76AAF0, 0xA3D820, 0x87ADA0, 0x7A5E20, 0x9F4A60, 0x9D8760, 0xBBD060,
            0x885210, 0xA4C330, 0xA5D350, 0x9D48D0, 0x72F300, 0x70B680,
        )),
    },
    'lite': {
        'id': 'FSR4L-i8',
        'shifts': [1, 0, 1, 2, 2, 1, 0, 0, 0],
        'scratch': 99820992,
        'initializer_bytes': 27392,
        'groups': [
            [0, 16, 16], 'post', [0, 64, 8], 'post', 'post', [0, 256, 4],
            'post', [0, 256, 4], 'post', [0, 32, 32],
        ],
        'standard': (0x677D90, (
            0x157850, 0x19B360, 0x60F1A0, 0x45F680, 0x34A6B0, 0x666B00, 0x253530,
            0x302240, 0x2108B0, 0x4D9400,
        )),
        'ultra': (0x6929C0, (
            0x157850, 0x19B360, 0x25DB10, 0x45F680, 0x34A6B0, 0x51DF90, 0x253530,
            0x5972A0, 0x2108B0, 0x3D13E0,
        )),
    },
}


def shader(binary, offset):
    """Read and bound a shader directly from an SDK FXZF record."""
    if offset < 0 or offset + 8 > len(binary):
        raise ValueError(f'invalid shader offset {offset:#x}')
    magic, size = struct.unpack_from('<4sI', binary, offset)
    if magic != b'FXZF' or not 20 <= size <= 4 * 1024 * 1024:
        raise ValueError(f'invalid FXZF header at {offset:#x}')
    stream = zlib.decompressobj()
    try:
        blob = stream.decompress(memoryview(binary)[offset + 8:offset + 8 + 2**21], size + 1)
    except zlib.error as error:
        raise ValueError(f'invalid FXZF payload at {offset:#x}') from error
    if not stream.eof or len(blob) != size or not blob.startswith(b'\x03\x02\x23\x07'):
        raise ValueError(f'invalid SPIR-V payload at {offset:#x}')
    return blob
