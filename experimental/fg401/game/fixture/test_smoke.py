"""Offline smoke parser and CLI tests. Never start a Wine process."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import smoke

PROFILES = [('performance', 1720, 720), ('ultraperf', 1146, 480), ('balanced', 2024, 847),
            ('quality', 2293, 960), ('performance', 1720, 720)]
CAMERA = 'near=0.05 far=8000 fov=0.857033 scale=0'


def write_rows(path, data):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=data[0].keys())
        writer.writeheader()
        writer.writerows(data)


def fixture(root):
    # Independent data for parser tests only. No as-if-real logs survive the test.
    record = dict(kcd_inputs=True, quality=True, frames=230, profiles=PROFILES)
    (root / 'check.json').write_text(json.dumps(record))
    game = ['FG_QUEUE_OBSERVER owner=dxgi mode=amd', 'FG_QUEUE_OBSERVER bound=metal_fsr4',
            'HUD_BOUNDARY_PROBE_BEGIN layout=separate-list explicit=0', 'BACKEND_START hr=00000000 count=0']
    dxgi = ['test SWAP_READY sdk=1 queue=1', 'test CONTEXT version=4.0.1 id=f600000081000001 shaders=78 mode=fast',
            'test PREPARE id=0 camera=static-test hudless=1 shaders=78']
    frames, cadence = [], []
    for phase, (name, w, h) in enumerate(PROFILES):
        start = 46 * phase
        game.append(f'PROFILE_PROBE_BEGIN phase={phase} name={name} frame={start}')
        dxgi.append(f'test INPUT calls={start+1} display=3440x1440 render={w}x{h} flags=8 {CAMERA}')
        for local in range(46):
            i = start + local
            game.append(f'KCD_INPUTS frame={local} render={w}x{h} {CAMERA}')
            if i < 5 or (i+1) % 60 == 0:
                dxgi.append(f'test DONE sequence={i+1} frame={i} metal=182 dx12=9 shared=1 gpu_ms=12')
            frames.append(dict(frame=i, backend=4, fsr4_dispatches=local+1, original_dispatches=0,
                               outstanding=0, reset=int(local == 0), context_creates=phase+1,
                               context_destroys=phase, generated_callbacks=i+1))
            cadence.append(dict(time_us=i*10000, mode='amd401', width=3440, height=1440,
                                render_width=w, render_height=h, game_ok=i+1, captured=i+1,
                                queue_copies=i+1, generated=i+1, missing=0, other_status=0, failures=0))
        n = start + 46
        game.extend([f'BACKEND_DRAIN phase={phase} hr=00000000 count={2*n} stats_hr=00000000 stats_count={2*n} refresh={2*n}',
                     f'HUD_BOUNDARY_PROBE_STATS captured={n} missing=0 generated={n}',
                     f'PROFILE_PROBE_END phase={phase} name={name} frames=46'])
    game.append('PASS direct_ffx_cube frames=230 captures=0 duration_s=10 contexts_created=5 contexts_destroyed=5 inflight_limit=1')
    (root / 'game.log').write_text('\n'.join(game) + '\n')
    (root / 'dxgi.log').write_text('\n'.join(dxgi) + '\n')
    write_rows(root / 'frames.csv', frames)
    write_rows(root / 'cadence.csv', cadence)


class SmokeTests(unittest.TestCase):
    def test_strict_reference316(self):
        record = dict(environment={'METAL_FG401_GAME': '0'}, profiles=[list(PROFILES[0])])
        game = ('FG_GAME_SWAPCHAIN attached=1 output=3440x1440\nFG_SCHEDULING async=1\n'
                'FG_INITIAL_PROVIDER active=f600000000c01006 legacy=f600000000c01006\n'
                'FG_GAME_CONTEXT output=3440x1440 render=1720x720 flags=8 '
                'provider=3.1.6 generation=amd input=legacy_no_world_camera\n')
        smoke.reference316(record, game)
        for bad in (game+game, '', game.replace('async=1', 'async=0'), game+'FG401_VERIFIED',
                    game.replace('active=f600000000c01006', 'active=f600000081000001')):
            with self.assertRaises(ValueError):
                smoke.reference316(record, bad)
        with self.assertRaises(ValueError):
            smoke.reference316(dict(record, environment={'METAL_FG401_GAME': '1'}), game)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='test-smoke-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        fixture(self.root)

    def test_quality_and_return(self):
        self.assertEqual(list(smoke.select_profiles(True, True)), PROFILES)
        with patch('builtins.print') as report:
            smoke.verify(self.root, kcd=True, quality=True)
        self.assertIn('230 inputs, 460 DXGI presents', report.call_args.args[0])
        with self.assertRaisesRegex(ValueError, 'requires --kcd-inputs'):
            smoke.select_profiles(False, True)

    def test_queue_pair_requires_matching_loader_and_dxgi(self):
        symbol = b'WfFgBindQueueObserver\0'
        flags = b'METAL_FG401_GAME\0METAL_FG_PRESENT_LOG\0'
        smoke.app.check_queue_pair(symbol, flags + symbol)
        for stale in (b'', symbol[:-1], b'WfFgBindQueueObserverOther\0'):
            with self.assertRaisesRegex(ValueError, 'loader'):
                smoke.app.check_queue_pair(stale, flags + symbol)
            with self.assertRaisesRegex(ValueError, 'DXGI'):
                smoke.app.check_queue_pair(symbol, flags + stale)

    def test_observed_warmup_and_missing_input(self):
        for name, valid in [('live3', True), ('live2', False)]:
            saved = smoke.app.BASE / 'smoke-runs' / name
            if not saved.exists():
                self.skipTest('archived startup trace unavailable')
            with self.subTest(run=name), patch('builtins.print') as report:
                if valid:
                    smoke.verify(saved, kcd=True, quality=True)
                    self.assertIn('230 inputs, 440 DXGI presents, 20 during warmup', report.call_args.args[0])
                else:
                    with self.assertRaisesRegex(ValueError, 'incomplete presentation'):
                        smoke.verify(saved, kcd=True, quality=True)

    def test_changed_rows(self):
        for file, index, field, value in [
            ('cadence.csv', 138, 'render_width', 2024), ('cadence.csv', 183, 'render_height', 959),
            ('cadence.csv', 184, 'render_width', 2293), ('cadence.csv', 229, 'mode', 'amd316'),
            ('cadence.csv', 184, 'queue_copies', 184), ('cadence.csv', 138, 'missing', 1),
            ('cadence.csv', 139, 'generated', 139), ('cadence.csv', 184, 'time_us', 1830000),
            ('frames.csv', 46, 'reset', 0), ('frames.csv', 92, 'fsr4_dispatches', 47),
            ('frames.csv', 138, 'context_creates', 3), ('frames.csv', 184, 'context_destroys', 3),
            ('frames.csv', 184, 'generated_callbacks', 1), ('frames.csv', 228, 'outstanding', 1)]:
            with self.subTest(file=file, index=index, field=field):
                path = self.root / file
                rows = smoke.rows(path, 230)
                previous = rows[index][field]
                rows[index][field] = value
                write_rows(path, rows)
                with self.assertRaisesRegex(ValueError, f'frame {index}$'):
                    smoke.verify(self.root)
                rows[index][field] = previous
                write_rows(path, rows)

    def test_changed_evidence(self):
        for file, old, new, error in [
            ('game.log', 'layout=separate-list', 'layout=fullscreen', 'missing scene evidence'),
            ('game.log', 'stats_count=368', 'stats_count=367', 'incomplete presentation'),
            ('game.log', 'captured=230 missing=0', 'captured=229 missing=1', 'incomplete presentation'),
            ('game.log', 'phase=4 name=performance frame=184', 'phase=4 name=quality frame=184', 'incomplete profile'),
            ('game.log', 'render=2293x960 '+CAMERA, 'render=2293x960 scale=1', 'wrong projection'),
            ('dxgi.log', 'INPUT calls=139', 'INPUT calls=140', 'wrong DXGI input'),
            ('dxgi.log', 'INPUT calls=185', 'INPUT calls=186', 'wrong DXGI input'),
            ('dxgi.log', 'sequence=180 frame=179', 'sequence=180 frame=178', 'incomplete fast graph')]:
            with self.subTest(file=file, old=old):
                path = self.root / file
                before = path.read_text()
                self.assertIn(old, before)
                path.write_text(before.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, error):
                    smoke.verify(self.root)
                path.write_text(before)

    def test_missing_and_truncated_csv(self):
        path = self.root / 'cadence.csv'
        write_rows(path, smoke.rows(path, 230)[:-1])
        with self.assertRaisesRegex(ValueError, 'incomplete cadence.csv'):
            smoke.verify(self.root)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            smoke.verify(self.root)

    def test_dxgi_override_is_local(self):
        private=self.root/'runs'
        private.mkdir()
        path = self.root / 'alternate.dll'
        path.write_bytes(b'argument routing test')
        original = smoke.app.DXGI
        argv = ['smoke.py', 'dry', '--kcd-inputs', '--quality', '--dry-run', '--dxgi', str(path)]
        def check(run, cfg, dry, profiles):
            self.assertTrue(dry)
            self.assertEqual(smoke.app.DXGI, path)
            self.assertEqual(list(profiles), PROFILES)
        with patch.object(smoke.app, 'BASE', private), patch.object(sys, 'argv', argv), \
             patch.object(smoke.app, 'inputs', return_value={}), \
             patch.object(smoke, 'run_smoke', side_effect=check) as mocked:
            smoke.main()
            mocked.assert_called_once()
        self.assertEqual(smoke.app.DXGI, original)

    def test_old_run_without_dll(self):
        saved = smoke.app.BASE / 'smoke-runs/kcd-profiles1'
        if not saved.exists():
            self.skipTest('archived kcd-profiles1 evidence unavailable')
        argv = ['smoke.py', 'kcd-profiles1', '--verify', '--dxgi', str(self.root / 'deleted.dll')]
        with patch.object(sys, 'argv', argv), patch.object(smoke.app, 'inputs', side_effect=AssertionError), \
             patch('builtins.print') as report:
            smoke.main()
        self.assertIn('138 inputs, 276 DXGI presents', report.call_args.args[0])
        with self.assertRaisesRegex(ValueError, 'not prepared with --quality'):
            smoke.verify(saved, kcd=True, quality=True)


if __name__ == '__main__':
    unittest.main()
