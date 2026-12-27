"""Offline tests for the async Cube driver. No Wine or GPU work."""
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import async_smoke as driver
import triplet

app, smoke = driver.app, driver.smoke
fixture = app.module('smoke_fixture', smoke.FIXTURE / 'test_smoke.py').fixture
GAME = 'CUBE_PINNED zero_weights=2304\nFG_SCHEDULING async=1\n'
TRACE = 'test ASYNC enabled=1\ntest ASYNC_DONE sequence=1 type=2 tid=120\ntest DONE sequence=1 frame=0\n'


class AsyncSmokeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_bad_evidence(self):
        self.assertEqual(driver.samples(TRACE, GAME), [1])
        for bad in ('', TRACE * 2, '\n'.join(reversed(TRACE.splitlines())),
                    TRACE + 'test ASYNC enabled=0', TRACE + 'test ERROR x',
                    TRACE.replace('type=2', 'type=20'), TRACE.replace('type=2', 'type=0'),
                    TRACE.replace('sequence=1 type', 'sequence=2 type'), TRACE + 'test ASYNC_DONE',
                    TRACE + 'test ASYNC_DONE sequence=1 type=2', TRACE + 'test DONE sequence=2 frame=1',
                    TRACE.replace('enabled=1', 'enabled=0'), TRACE + 'test ASYNC_FALLBACK reason=test'):
            with self.subTest(trace=bad), self.assertRaises(ValueError):
                driver.samples(bad, GAME)
        for bad in ('', GAME * 2, GAME + 'ERROR x', GAME + 'CUBE_PASS frame=0',
                    GAME.replace('2304', '23040'), GAME.replace('async=1', 'async=0'),
                    GAME + 'ASYNC_FALLBACK', GAME + 'FG_SCHEDULING async=0'):
            with self.subTest(game=bad), self.assertRaises(ValueError):
                driver.samples(TRACE, bad)

    def test_interleaved_pinned_marker(self):
        prefix = 'SCENE_AUX_TIMING frame=0 work_ms=446.742600 previous_aux_ms='
        suffix = '0.954100 memory_ms=0.134300 ui_ms=0.356600\n'
        marker, scheduling = GAME.splitlines(keepends=True)
        game = prefix + marker + suffix + scheduling
        self.assertEqual(driver.samples(TRACE, game), [1])
        timing = prefix + suffix
        for i in range(len('SCENE_AUX_TIMING '), len(timing) - 1):
            self.assertEqual(driver.samples(TRACE, timing[:i] + marker + timing[i:] + scheduling), [1])
        for bad in (game.replace('2304', '0'), game.replace('memory_ms=', ''),
                    game + marker, game + prefix + marker, prefix + marker + scheduling):
            with self.assertRaises(ValueError):
                driver.samples(TRACE, bad)

    def full_fixture(self, diagnostics=False):
        fixture(self.root)
        check = self.root / 'check.json'
        record = json.loads(check.read_text())
        record.update(environment={'METAL_FG401_ASYNC': '1'}, live_start=False, diagnostics=diagnostics)
        check.write_text(json.dumps(record))
        game = self.root / 'game.log'
        game.write_text(GAME + game.read_text())
        trace = self.root / 'dxgi.log'
        data = re.sub(r'test DONE sequence=(\d+)', r'test ASYNC_DONE sequence=\1 type=2\n\g<0>', trace.read_text())
        if diagnostics:
            data += ('test CAMERA installed=1\ntest CAMERA frame=1\n'
                     'test TRIPLET status=saved previous=1 generated=2 current=2 format=28\n')
        trace.write_text('test ASYNC enabled=1\n' + data)

    def test_pinned_marker_inside_input_gate(self):
        marker='CUBE_PINNED zero_weights=2304'
        raw='INPUT_GATE 1'+marker+'\n 0 446511\n'
        self.assertEqual(driver.separate_pinned(raw),marker+'\nINPUT_GATE 1 0 446511\n')
        for bad in (raw.replace('446511','?'),raw.replace(' 0 ',' ')):
            self.assertEqual(driver.separate_pinned(bad),bad)

    def test_pinned_marker_before_timing_newline(self):
        marker='CUBE_PINNED zero_weights=2304'
        row='SCENE_AUX_TIMING frame=0 work_ms=331.500600 previous_aux_ms=0.078100 memory_ms=0.270900 ui_ms=0.347400'
        raw=row+marker+'\n\r\nnext\n'
        self.assertEqual(driver.separate_pinned(raw),marker+'\n'+row+'\r\nnext\n')
        bad=raw.replace('0.347400','?')
        self.assertEqual(driver.separate_pinned(bad),bad)

    def test_full_profiles_and_replay(self):
        self.full_fixture()
        with patch('builtins.print'), patch.object(app, 'run_dir', return_value=self.root) as lookup, \
                patch.object(smoke, 'run_smoke', side_effect=AssertionError('unexpected launch')):
            driver.main(['offline', '--verify'])
            lookup.assert_called_once_with('offline', 'smoke-runs')
            self.assertEqual(driver.verify(self.root)['async_samples'], [1, 2, 3, 4, 5, 60, 120, 180])
        for flag in ('diagnostics', 'live_start'):
            with self.assertRaisesRegex(ValueError, 'run did not use'):
                driver.verify(self.root, **{flag: True})
        (self.root / 'frames.csv').write_text('')
        with self.assertRaisesRegex(ValueError, 'incomplete frames.csv'):
            driver.verify(self.root)
        (self.root / 'dxgi.log').unlink()
        with self.assertRaises(FileNotFoundError):
            driver.verify(self.root)

    @patch.object(triplet, 'SIZE', (1, 1))
    @patch('builtins.print')
    def test_diagnostics(self, report):
        self.full_fixture(True)
        folder = self.root / 'triplet'
        folder.mkdir()
        meta = dict(version=1, width=1, height=1, format=28, transfer=0, row_bytes=4,
                    previous_id=1, generated_id=2, current_id=2)
        for i, name in enumerate(triplet.FRAMES, 1):
            data = bytes([i, 0, 0, 255])
            (folder / (name + '.raw')).write_bytes(data)
            meta[name + '_sha256'] = sha256(data).hexdigest()
        path = folder / 'triplet.json'
        path.write_text(json.dumps(meta))
        self.assertEqual(driver.verify(self.root)['triplet']['metadata'], meta)
        path.write_text(json.dumps(dict(meta, previous_id=2, generated_id=3, current_id=3)))
        with self.assertRaisesRegex(ValueError, 'wrong triplet'):
            driver.verify(self.root)
        (folder / 'current.raw').write_bytes(bytes(4))
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            driver.verify(self.root)

    def test_saved_sync_run(self):
        saved = app.BASE / 'smoke-runs/kcd-quality1'
        if not saved.exists():
            self.skipTest('archived synchronous run unavailable')
        with patch('builtins.print'):
            smoke.verify(saved, kcd=True, quality=True)
        with self.assertRaisesRegex(ValueError, 'missing async request'):
            driver.verify(saved)

    @patch.object(smoke, 'run_smoke', side_effect=AssertionError('unexpected launch'))
    def test_wrong_binaries(self, run_smoke):
        dll, lib = self.root / 'dxgi.dll', self.root / 'game.dylib'
        dll.write_bytes(b'old game build')
        with self.assertRaisesRegex(ValueError, 'async game DXGI'):
            driver.launch(self.root, dll, lib, True, False, False)
        dll.write_bytes('METAL_FG401_ASYNC'.encode('utf-16-le') + b'ASYNC_DONE sequence=')
        for data in (b'', b'CUBE_PINNED zero_weights=2304\nCUBE_PASS frame=0'):
            lib.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'pinned library'):
                driver.launch(self.root, dll, lib, True, False, False)


if __name__ == '__main__':
    unittest.main()
