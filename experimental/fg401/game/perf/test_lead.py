"""Offline checks for the Cube mouse trace. No Wine, Metal or input devices."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import lead
import verify_city


class HudTiming(unittest.TestCase):
    def test_control_requires_both_orders_and_all_samples(self):
        complete = (1, 2, 3, 4, 15, 30, 45, 150, 165, 180)
        pending = (60, 75, 90, 105, 120, 135)
        trace = ''.join(f'log HUD_AT_PRESENT captured={i} pending={int(i in pending)}\n'
                        for i in sorted(complete + pending))
        verify_city.check_marks(trace)
        for bad in ('', trace + trace, trace + 'HUD_MARK_SKIP', trace.replace('pending=1', 'pending=0', 1),
                    trace.replace('captured=165', 'captured=150'), trace.split('\n', 1)[1]):
            with self.assertRaises(ValueError):
                verify_city.check_marks(bad)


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
        self.assertEqual((r['over_two'], r['uniform_event_mean']), (0, 80))

    def test_sky_deadline(self):
        self.data['environment']['WF_CUBE_SCHEDULE'] = 'W'
        log=[]
        for line in self.lines:
            if line.startswith('INPUT_SAMPLE '):
                fields=line.split()
                i=int(fields[1])
                fields[2]='W'
                log.append(f'SKY_DONE {i} {int(fields[3])+200}')
                line=' '.join(fields)
            if line.startswith('HUD_ORDERED '):
                log.append(f"EARLY_PRESENT {self.rows[i]['before']}")
            log.append(line.replace('INPUT_GATE 16 31 ', 'INPUT_GATE 16 30 '))
        self.lines=log
        # 650000 - 633500 is exactly the 16.5 ms cap. The sky work
        # occupies part of it and should not start another wait.
        self.rows[15].update(returned=633500,released=633500)
        self.assertEqual(self.read()['within_one'],13)
        self.rows[15].update(returned=633501,released=633501)
        with self.assertRaisesRegex(ValueError,'sky input deadline'):
            self.read()
        # A discontinuity must disable the extra delay but keep the lead cap.
        self.rows[14].update(returned=570000,released=570000)
        self.rows[15].update(returned=640001,released=640001)
        self.assertEqual(self.read()['over_two'],0)
        for before,after in [('SKY_DONE 16 ', 'DROPPED '),('SKY_DONE 16 646200','SKY_DONE 16 647001'),
                             ('INPUT_GATE 16 30 ','INPUT_GATE 16 29 ')]:
            with self.subTest(before=before), patch.object(self,'lines',[s.replace(before,after) for s in log]):
                with self.assertRaises(ValueError):
                    self.read()

    def test_no_double_wait(self):
        for mode in (2,3,4):
            with self.assertRaisesRegex(ValueError,'queue comparison'):
                lead.run('bad','SW',24,True,queue_mode=mode,dll=Path('unused'))

    def test_stress_requires_matched_blocks(self):
        for order,mode in [('S',0),('SSS',0),('SW',0),('ZZ',0),('AA',None)]:
            with self.subTest(order=order), self.assertRaisesRegex(ValueError,'stress needs'):
                lead.run('bad',order,24,True,queue_mode=mode,dll=Path('unused'),stress=True)

    def test_stress_draws_are_checked_in_order(self):
        normal='CLOUD_DRAW steps=48\n'
        dense='CLOUD_DRAW steps=56\n'
        valid=normal*24+dense*24
        lead.check_draws(valid,'SS',24,1,True)
        for log in ('',dense*24+normal*24,normal*48,valid+normal,valid.replace('56','0',1)):
            with self.assertRaisesRegex(ValueError,'workload'):
                lead.check_draws(log,'SS',24,1,True)

    def test_long_intervals_are_weighted_by_elapsed_time(self):
        points = [dict(period=p, real=50, lead=i, merged=False, poll=.5, worst=16, out=32)
                  for p,i in ((20,2),(60,3))]
        self.assertEqual(lead.describe(points)['uniform_event_mean'], 75)
        self.assertEqual(lead.describe(points)['over_two'], 1)

    def test_queue_evidence(self):
        ui = 'UI_REFERENCE recorded=2\n'
        cadence = 'INPUT_POLICY enabled=3 target_lead=2 fraction=32 cap_us=20000\n'
        short = 'INPUT_POLICY enabled=2 target_lead=2 divisor=7 cap_us=5000\n'
        wait = 'INPUT_PACE id=60 before=3 after=2 wait_us=11220 budget_us=11200 cap_us=17500\n'
        lead.check_policy(ui, 0)
        lead.check_policy(ui + cadence + wait, 3)
        overlap=cadence.replace('enabled=3','enabled=4').replace('fraction=32','handoff=metal')
        hit=ui+overlap+wait.replace('11220','10600')+'INPUT_HANDOFF id=60 value=60 released=1\n'
        lead.check_policy(hit,4)
        for bad in (hit.replace('10600','11200'),hit.replace('released=1','released=0'),
                    hit.replace('value=60','value=0'),hit.replace('after=2','after=1'),
                    hit+'ERROR async_worker=failed\n',hit+'INPUT_HANDOFF id=60 value=61 released=1\n'):
            with self.assertRaises(ValueError):
                lead.check_policy(bad,4)
        with self.assertRaises(ValueError):
            lead.check_policy(ui + overlap + wait, 4)
        with self.assertRaises(ValueError):
            lead.check_policy(ui + cadence + wait, 4)
        lead.check_policy(ui + short + wait.replace('11220', '4000'), 2)
        for bad in (ui, ui + cadence, ui + cadence * 2 + wait, ui + short + wait,
                    ui + cadence + wait.replace('11220', '0'), cadence + wait,
                    ui + cadence + wait + 'INPUT_PACE skip=query id=120',
                    ui.replace('=2','=20') + cadence + wait):
            with self.assertRaises(ValueError):
                lead.check_policy(bad, 3)
        with self.assertRaises(ValueError):
            lead.check_policy(ui + wait, 0)

    def test_dxgi_only_and_cloud_control(self):
        self.data['environment']['WF_CUBE_SCHEDULE'] = 'Q'
        lines = []
        present_counts = iter(row['before'] for row in self.rows)
        for line in self.lines:
            if line.startswith('HUD_ORDERED '):
                lines.append(f'EARLY_PRESENT {next(present_counts)}')
            if line.startswith('INPUT_SAMPLE '):
                parts = line.split()
                parts[2] = 'Q'
                line = ' '.join(parts)
            lines.append(line)
        self.lines = lines
        self.assertEqual(self.read()['n'], 14)
        self.data['environment']['WF_CUBE_SCHEDULE'] = 'Z'
        self.lines = [s.replace(' Q ', ' Z ').replace('steps=48','steps=0') for s in lines
                      if not s.startswith(('EARLY_PRESENT ', 'HUD_ORDERED '))]
        self.assertEqual(self.read()['n'], 14)
        self.lines[self.lines.index('CLOUD_DRAW steps=0')] = 'CLOUD_DRAW steps=48'
        with self.assertRaisesRegex(ValueError, 'workload'):
            self.read()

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
