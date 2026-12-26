import unittest
from measure import generation_time, compute_samples, cadence_gaps, present_lead


def done(n):
    return f' DONE sequence={n} frame={n+3} metal=182 dx12=9 shared=1 gpu_ms=12.01 wall_ms=14.2\n'


class MeasureTests(unittest.TestCase):
    def test_lead(self):
        row=dict(game_ok='60',generated='40',dxgi_hr='00000000',stats_hr='00000000',
                 dxgi_count='97',stats_count='97')
        self.assertEqual(present_lead([row,dict(dxgi_hr=''),row]),{3:2})
        for bad in [[],[dict(dxgi_hr='')],[dict(row,stats_count='95')],[dict(row,game_ok='0')]]:
            with self.assertRaises(ValueError):
                present_lead(bad)

    def test_present_pause(self):
        test=lambda *xs: cadence_gaps([{'time_us':str(x)} for x in xs])
        self.assertEqual(test(0,50000,150000,1179931),
                         dict(max_ms=1029.931,max_end_us=1179931,over50ms=2,over100ms=1))
        for times in [(),(0,),(5,5),(100,7)]:
            with self.assertRaises(ValueError):
                test(*times)

    def test_async_samples(self):
        trace='test ASYNC enabled=1\ntest ASYNC_DONE sequence=60 type=2 tid=45 head_ms=0 middle_ms=1.5 tail_ms=3\n'+done(60)
        timings=generation_time(trace, 50, 69)
        self.assertEqual(compute_samples(trace,timings)['head_ms_median'],0)
        for bad in [trace*2, trace.replace('type=2','type=1'), trace.replace('60','5'),
                    trace.replace('head_ms=0',''), trace+' ASYNC_FALLBACK reason=batch']:
            with self.assertRaises(ValueError):
                compute_samples(bad,timings)

    def test_counter_window(self):
        trace = ''.join(done(n) for n in [1,2,3,4,5,60,120,180])
        self.assertEqual(generation_time(trace, 60, 180)['n'], 2)
        self.assertEqual(generation_time(trace, 2, 60)['n'], 4)
        self.assertIsNone(generation_time(trace, 60, 119))

    def test_bad_trace(self):
        for trace in ['', done(60)*2, done(60).replace('12.01', '0')]:
            with self.assertRaises(ValueError):
                generation_time(trace, 59, 61)


if __name__ == '__main__':
    unittest.main()
