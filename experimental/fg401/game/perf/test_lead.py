"""Offline checks for the Cube mouse trace. No Wine, Metal or input devices."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import lead


class InputTrace(unittest.TestCase):
    def setUp(self):
        self.data = {'environment': {'WF_CUBE_SCHEDULE': '1', 'WF_CUBE_PRECISE': '1',
                                     'WF_CUBE_VISIBLE': '1'},
                     'frames': 24, 'visible': True, 'profiles': [['performance', 1720, 720]]}
        self.lines = ['FG_PACING_SWAPCHAIN query=0 version=3.1.7', 'FG_PACING mode=default',
                      'model=4.1.2 lazy=1 verified=1', 'FG401_ARCHIVE hits=182 misses=0 saved=0',
                      'KCD_LITE model=FSR4L-i8 version=4.1.2 graph=abc display=3440x1440 passes=10 rcas=0.7000 end',
                      'PROFILE_PROBE_BEGIN phase=0 name=performance frame=0']
        self.rows = []
        prev = 0
        for i in range(24):
            at = 10000 + 40000*i
            # Hold position for three extra frames after the last event at i=10.
            j = 10 if 11 <= i <= 13 else i
            x, stamp = j/100, 8000 + 40000*j
            count = max(0, 2*i-1)
            self.lines.extend([f'CUBE_MOUSE {i} {j+4} {stamp}', f'INPUT_GATE {i} {count} {at-3000}',
                               f'INPUT_SAMPLE {i} 1 {at-4000} {at} {x} {prev}', 'CLOUD_DRAW steps=48',
                               f'DLL_NATIVE_FRAME frame={i+1} gpu_ms=9', 'HUD_ORDERED scene_then_hud=1'])
            self.rows.append(dict(i=i, cap=0, start=at, returned=at+15000, released=at+15000,
                                  before=count, after=count, first=at+40000, second=at+60000))
            prev = x
        self.lines.append('PROFILE_PROBE_END phase=0 name=performance frames=24')

    def read(self):
        files = {'check.json': json.dumps(self.data), 'game.log': '\n'.join(self.lines)}
        queries = [dict(q1=1, q2=1, gap1=500, gap2=500)]*24
        with patch.object(Path, 'read_text', lambda path, **kw: files[path.name]), \
             patch.object(lead.app, 'sha', return_value='abc'), \
             patch.object(lead.smoke, 'rows', return_value=self.rows), \
             patch.object(lead.pacing, 'observation', return_value=queries):
            mode = self.data['environment']['WF_CUBE_SCHEDULE']
            return lead.describe(lead.analyze(Path('.'), mode, 24)[mode])

    def test_deadline(self):
        self.data['environment']['WF_CUBE_SCHEDULE'] = 'M'
        log = []
        for line in self.lines:
            if line.startswith('INPUT_SAMPLE '):
                fields = line.split()
                i = int(fields[1])
                fields[2] = 'M'
                line = ' '.join(fields)
            if line.startswith('HUD_ORDERED '):
                log.append(f'EARLY_PRESENT {max(0, 2*i - 1)}')
            log.append(line.replace('INPUT_GATE 16 31 ', 'INPUT_GATE 16 30 '))
        self.lines = log
        self.assertEqual(self.read()['within_one'], 13)
        # With a 55 ms previous cycle, waiting 10 ms cannot release two
        # outputs under the 39% policy.
        self.rows[15].update(returned=640000, released=640000)
        with self.assertRaisesRegex(ValueError, 'input deadline not reached'):
            self.read()

    def test_motion_and_stop(self):
        r = self.read()
        self.assertEqual((r['move_n'], r['stop_n'], r['move'], r['stop']), (11, 1, 62, 62))
        self.assertEqual((r['lead'], r['post'], r['real'], r['input_wait']), (1, 3, 60, 2))
        self.assertEqual((r['real_fps'], r['dxgi_fps']), (25, 50))

    def test_interleaved_hud(self):
        hud = '2026-12-27 11:28:22.525 wine[9755:91313] metal-HUD: 197,1.0,2.0,3.0,4.0'
        frame = 'DLL_NATIVE_FRAME frame=101 gpu_ms=7.344583'
        raw = frame.replace('=101', '='+hud+'\n101')
        self.assertEqual(lead.separate_hud(raw), hud+'\n'+frame)
        for bad in (raw.replace('197,', '?, '), raw.replace('101 ', ''), raw.replace('4.0', '')):
            self.assertEqual(lead.separate_hud(bad), bad)

    def test_missing_or_inconsistent(self):
        for old, new in [('CUBE_MOUSE 12 ', 'missing '), ('CUBE_MOUSE 12 14 408000', 'CUBE_MOUSE 12 14 408001'),
                         ('INPUT_GATE 16 31', 'INPUT_GATE 16 30'), ('HUD_ORDERED ', 'missing '),
                         ('CUBE_MOUSE 9 13 368000', 'CUBE_MOUSE 9 13 370001')]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                with patch.object(self, 'lines', [line.replace(old, new) for line in self.lines]):
                    self.read()

    def test_no_motion(self):
        for i, line in enumerate(self.lines):
            if line.startswith('CUBE_MOUSE '):
                self.lines[i] = ' '.join(line.split()[:2]) + ' 4 8000'
            elif line.startswith('INPUT_SAMPLE '):
                self.lines[i] = ' '.join(line.split()[:-2]) + ' 0 0'
        with self.assertRaisesRegex(ValueError, 'not enough changed mouse samples'):
            self.read()

    def test_visibility(self):
        self.data['visible'] = False
        with self.assertRaisesRegex(ValueError, 'invalid mouse profile'):
            self.read()


if __name__ == '__main__':
    unittest.main()
