"""Offline tests, no Wine, game, or GPU required."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import triplet


class DisplayTests(unittest.TestCase):
    def test_bounds(self):
        for size in ((1280, 720), (1366, 768), (3440, 1440), (3840, 2160)):
            self.assertTrue(triplet.supported_display(*size))
        for size in ((1278, 720), (1280, 702), (1921, 1080), (1920, 1081), (3842, 2160)):
            self.assertFalse(triplet.supported_display(*size))


class TripletTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.manifest = self.folder / 'triplet.json'
        size = patch.object(triplet, 'supported_display', lambda w, h: (w, h) == (2, 1))
        size.start()
        self.addCleanup(size.stop)
        self.fixture()

    def fixture(self, fmt=28, frames=None):
        if frames is None:
            frames = [(1, 2), (0xff000000, 3), (4, 2)]
        metadata = dict(version=1, previous_id=0, generated_id=1, current_id=1,
                        width=2, height=1, format=fmt, row_bytes=16 if fmt == 10 else 8, transfer=0)
        for name, pixels in zip(triplet.FRAMES, frames):
            raw = struct.pack('<8e' if fmt == 10 else '<2I', *pixels)
            (self.folder / (name + '.raw')).write_bytes(raw)
            metadata[name + '_sha256'] = hashlib.sha256(raw).hexdigest()
        self.manifest.write_text(json.dumps(metadata))
        self.metadata = metadata

    def test_packed(self):
        for fmt in (28, 29, 87, 91):
            self.fixture(fmt)
            report = triplet.verify(self.folder)
            self.assertEqual(report['metadata'], self.metadata)
            self.assertEqual(report['black_only_in_generated'], 1)
            self.assertEqual(report['changed_rgb_pixels']['previous_to_current'], 1)
            self.assertEqual(report['identical_rgb'], [])
            self.assertEqual(report['all_black'], [])

    def test_pre_ui_pair(self):
        self.assertIsNone(triplet.verify(self.folder)['pre_ui_changed_rgb_pixels'])
        for key in ('previous','current'):
            raw = struct.pack('<2I', 1, 2)
            path = self.folder / ('clean_' + key + '.raw')
            path.write_bytes(raw)
            self.metadata['clean_' + key + '_sha256'] = hashlib.sha256(raw).hexdigest()
            self.manifest.write_text(json.dumps(self.metadata))
            if key == 'previous':
                with self.assertRaisesRegex(ValueError, 'incomplete pre-UI'):
                    triplet.verify(self.folder)
        self.assertEqual(triplet.verify(self.folder)['pre_ui_changed_rgb_pixels'],
                         {'previous': 0, 'current': 1})
        path.write_bytes(struct.pack('<2I', 2, 1))
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            triplet.verify(self.folder)

    def test_rgb10_ignores_only_two_alpha_bits(self):
        self.fixture(24, [(1, 2), (0xc0000000, 0), (0x20000001, 2)])
        report = triplet.verify(self.folder)
        self.assertEqual(report['all_black'], ['generated'])
        self.assertEqual(report['black_only_in_generated'], 2)
        self.assertEqual(report['changed_rgb_pixels']['previous_to_current'], 1)

    def test_alpha_only_change_or_duplicate(self):
        self.fixture(28, [(1, 2), (0xff000001, 2), (1, 2)])
        report = triplet.verify(self.folder)
        self.assertEqual(len(report['identical_rgb']), 3)
        self.assertEqual(report['black_only_in_generated'], 0)

    def test_float(self):
        self.fixture(10, [[-0., 0., 0., 1.] * 2, [0., 0., 0., 0.] * 2, [-.1, 0., 1., 1.] * 2])
        report = triplet.verify(self.folder)
        self.assertEqual(report['all_black'], ['previous', 'generated'])
        self.assertEqual(report['identical_rgb'], ['previous_to_generated'])
        self.assertEqual(report['black_only_in_generated'], 0)
        self.fixture(10, [[float('nan')] * 8] * 3)
        with self.assertRaisesRegex(ValueError, 'non-finite'):
            triplet.verify(self.folder)

    def test_corrupt_metadata(self):
        for field, value in [('format', 0), ('previous_id', -1), ('previous_id', False),
                             ('version', 2), ('width', 1), ('height', None), ('transfer', 3),
                             ('generated_id', 0), ('current_id', 3), ('row_bytes', 256),
                             ('generated_sha256', 'a' * 64)]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.manifest.write_text(json.dumps({**self.metadata, field: value}))
                triplet.verify(self.folder)
        self.manifest.write_text('{"version":1,' + json.dumps(self.metadata)[1:])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            triplet.verify(self.folder)

    def test_missing_and_damaged_files(self):
        raw = self.folder / 'generated.raw'
        for size in (0, 7, 8, 9):
            raw.write_bytes(bytes(size))
            with self.assertRaisesRegex(ValueError, 'SHA-256' if size == 8 else 'byte count'):
                triplet.verify(self.folder)
        raw.unlink()
        with self.assertRaises(FileNotFoundError):
            triplet.verify(self.folder)
        self.manifest.unlink()
        with self.assertRaises(FileNotFoundError):
            triplet.verify(self.folder)


if __name__ == '__main__':
    unittest.main()
