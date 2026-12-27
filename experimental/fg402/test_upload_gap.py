"""Offline checks for the camera cache regression and output timing."""
import unittest

from upload_gap import spacing, verify_maps, verify_rows


class UploadGapTests(unittest.TestCase):
    def test_one_generated_for_each_input(self):
        def row(i, n):
            return dict(mode='amd402', width='3440', height='1440', render_width='1720',
                        render_height='720', game_ok=str(i), captured=str(n), generated=str(n),
                        queue_copies=str(n), failures='0', missing='0', other_status='0')
        rows = [row(i, i) for i in range(1, 25)]
        control = [row(i, i-i//3) for i in range(1, 25)]
        self.assertEqual(verify_rows(rows, 24), 24)
        self.assertEqual(verify_rows(control, 24, True), 16)
        for bad in ([], rows[:-1], control, [rows[1], *rows[1:]], [row(1, 0), *rows[1:]],
                    [dict(rows[0], queue_copies='0'), *rows[1:]],
                    [dict(rows[0], missing='1'), *rows[1:]]):
            with self.assertRaises(ValueError):
                verify_rows(bad, 24)

    def test_cache_report(self):
        report = ' CAMERA_UPLOAD frames=192 misses=0 map_adds=4 map_views=64 evictions=536'
        self.assertEqual(verify_maps(report, 192, min_adds=2)['map_views'], 64)
        for bad in ('', report*2, report.replace('views=64', 'views=63'),
                    report.replace('evictions=536', 'evictions=0'), report.replace('adds=4', 'adds=1'),
                    report.replace('misses=0', 'misses=1'), report.replace('192', '191')):
            with self.assertRaises(ValueError):
                verify_maps(bad, 192, min_adds=2)

    def test_gaps_and_poll_uncertainty(self):
        rows = [dict(i=i, first=i*32000+16000, second=i*32000+32000) for i in range(98)]
        queries = [dict(i=i, q1=0, gap1=500, q2=0, gap2=500) for i in range(98)]
        self.assertEqual(spacing(rows, queries)['all']['fps'], 62.5)
        # A long interval at a load transition must remain in the results.
        rows[96]['first'] = rows[96]['second'] = rows[95]['second']+51000
        rows[97]['first'] += 19000
        rows[97]['second'] += 19000
        queries[96]['gap1'] = 20000
        timing = spacing(rows, queries)
        self.assertEqual(timing['startup']['outputs'], 15)
        self.assertEqual(timing['all']['outputs'], 180)
        self.assertEqual(timing['long_intervals'], [dict(input=96, output=1, ms=51, poll_ms=20)])
        result = timing['56']
        self.assertEqual(result['merged'], 1)
        self.assertEqual(result['over_50ms'], 1)
        self.assertEqual(result['confirmed_over_33ms'], 0)
        queries[96]['gap1'] = 500
        self.assertEqual(spacing(rows, queries)['all']['confirmed_over_33ms'], 1)
        for bad in (rows[:-1], [rows[1], *rows[1:]], [dict(rows[0], first=0), *rows[1:]],
                    [*rows[:-1], dict(rows[-1], second=1)]):
            with self.assertRaises(ValueError):
                spacing(bad, queries)
        with self.assertRaises(ValueError):
            spacing(rows, [dict(queries[0], q1=-1), *queries[1:]])
