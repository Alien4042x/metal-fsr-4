import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from measure import (generation_time, compute_samples, cadence_gaps, present_lead, verify_provider,
                     measure, check_generation, generation_runs)


def done(n):
    return f' DONE sequence={n} frame={n+3} metal=182 dx12=9 shared=1 gpu_ms=12.01 wall_ms=14.2\n'


class MeasureTests(unittest.TestCase):
    def test_partial_generation_runs(self):
        rows=[dict(game_ok=i,generated=n,captured=n) for i,n in enumerate([8,8,9,10,10,10,11,11])]
        self.assertEqual(generation_runs(rows),dict(starts=2,stops=2,consecutive_generated_pairs=1))
        for bad in [[],rows[:2],rows[::2],rows[:3]+[dict(rows[3],captured=9)],
                    rows[:3]+[dict(rows[3],captured=11,generated=11)]]:
            with self.assertRaises(ValueError):
                generation_runs(bad)

    def test_require_mixed(self):
        check_generation(12,5,5,True)
        check_generation(12,12,12,False)
        for args in [(12,5,5,False),(12,12,12,True),(12,13,13,True),(12,0,0,True),
                     (12,6,5,True),(12,12,11,False)]:
            with self.assertRaises(ValueError):
                check_generation(*args)
        with self.assertRaises(ValueError):
            measure(None, originals_only=True, mixed=True)

    def test_provider(self):
        trace='CONTEXT version=4.0.2 id=f600000001000002 shaders=78 mode=fast skipped=0'
        verify_provider('amd402',trace)
        verify_provider('amd401',trace.replace('4.0.2','4.0.1').replace('001000002','081000001'))
        for mode, bad in [('amd401',trace), ('idle',trace), ('amd402',''), ('amd402',trace+' ERROR '),
                          ('amd402',trace.replace('78','77')), ('amd402',trace.replace('001000002','081000001'))]:
            with self.assertRaises(ValueError):
                verify_provider(mode,bad)
        for kwargs in [dict(baseline=True),dict(require_async=True)]:
            with self.assertRaises(ValueError):
                measure(None, originals_only=True, **kwargs)

    def test_loaded_provider_without_generation(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/'dxgi.log').write_text('CONTEXT version=4.0.2 id=f600000001000002 shaders=78 mode=fast skipped=0\n')
            header=('time_us,mode,width,height,render_width,render_height,game_ok,other_status,generated,'
                    'failures,captured,queue_copies,missing,dxgi_hr,dxgi_count,stats_hr,stats_count\n')
            rows=''.join(f'{i*25000},amd402,3440,1440,1720,720,{i},0,0,0,0,0,0,00000000,{i},00000000,{i}\n'
                         for i in range(1,6))
            (p/'cadence.csv').write_text(header+rows)
            (p/'steam.log').write_text(''.join(f'metal-HUD: {i},1,1,25,11,25,11\n' for i in (3,5)))
            result=measure(p,.1,originals_only=True)
            self.assertEqual((result['generated'],result['game_ok'],result['hud']['fps']),(0,4,40))
            with self.assertRaises(ValueError):
                measure(p,.1)
            for value in ('1',''):
                (p/'cadence.csv').write_text(header+rows.replace('720,5,0,0,',f'720,5,0,{value},'))
                with self.assertRaises(ValueError):
                    measure(p,.1,originals_only=True)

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
