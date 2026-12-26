import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import latency
import response
import temporal
import pacing
import camera_input


class LatencyTest(unittest.TestCase):
    def test_schedule_trace(self):
        rows=[dict(start=100*i+2,i=i,released=100*i+95,returned=100*i+90) for i in range(240)]
        log=['INPUT_SAMPLE %d %s %d %d 0 0'%(i,'AGL'[i%48//16],100*i+1,100*i+2)
             for i in range(240)]
        def verify(lines):
            return camera_input.validate(rows,'\n'.join(lines),'AGL',48,True)
        pairs=verify(log)
        self.assertEqual(pairs[32],('L',.001))
        for bad in [log[1:],log[::-1],[log[0].replace(' A ',' L ')]+log[1:],
                    [log[0].replace(' 1 2 ',' 2 1 ')]+log[1:],log[:-1]+['INPUT_SAMPLE 239 L 23901 23902 1 0']]:
            with self.assertRaises(ValueError):verify(bad)
        hud=[s.replace(' A ',' H ').replace(' G ',' D ').replace(' L ',' F ') for s in log]
        with self.assertRaises(ValueError):
            camera_input.validate(rows,'\n'.join(hud),'HDF',48,True)
        hud='\n'.join(s+'\nHUD_ORDERED scene_then_hud=1' for s in hud)
        self.assertEqual(len(camera_input.validate(rows,hud,'HDF',48,True)),240)
        busy=[dict(r,before=i,after=i) for i,r in enumerate(rows)]
        sky='\n'.join(('SKY_NEXT skip_gate=1\n' if i%48 else '')+
                      s.replace(' A ',' P ').replace(' G ',' P ').replace(' L ',' P ')+
                      '\nHUD_ORDERED scene_then_hud=1' for i,s in enumerate(log))
        self.assertEqual(len(camera_input.validate(busy,sky,'P',48,True)),240)
        with self.assertRaises(ValueError):
            camera_input.validate(busy,sky.replace('SKY_NEXT skip_gate=1','',1),'P',48,True)
        half=sky.replace('SKY_NEXT skip_gate=1','SKY_HALF cap_us=2500').replace(' P ',' B ')
        self.assertEqual(len(camera_input.validate(busy,half,'B',48,True)),240)
        with self.assertRaises(ValueError):
            camera_input.validate(busy,half.replace('2500','5000',1),'B',48,True)
        points=[dict(i=i,method=m) for i,(m,_) in enumerate(pairs) if i//48 in (0,4)]
        self.assertEqual({k:len(v) for k,v in pacing.groups(points,48,'AGL').items()},
                         {'A':12,'G':12,'L':12})
        with self.assertRaises(ValueError):pacing.groups(points[12:],48,'AGL')

    def test_pacing(self):
        prefix='FG_PACING_SWAPCHAIN query=0 version=3.1.7\r\n'
        accepted=prefix+'FG_PACING mode=even rc=0\n'
        env={'METAL_FG_AMD_PACING':'even'}
        self.assertEqual(latency.pacing(accepted,env,'even'),'3.1.7')
        self.assertEqual(latency.pacing(prefix+'FG_PACING mode=default',{},'default'),'3.1.7')
        for data in ('',prefix,accepted*2,accepted.replace('rc=0','rc=1'),
                     accepted.replace('query=0','query=1'),accepted.replace('even rc=0','default')):
            with self.assertRaises(ValueError):
                latency.pacing(data,env,'even')
        with self.assertRaises(ValueError):
            latency.pacing(accepted,{},'even')

    def test_shader_paths(self):
        src=(temporal.root/'src'/temporal.shader).read_text()
        native=(temporal.runtime/'fsr4_full_metal_register_final.mm').read_text()
        ms,mm=temporal.combine(temporal.metal(src,True),temporal.native(native,True))
        self.assertIn('p.width==3440&&p.height==1440&&capHeight==720',mm)
        self.assertEqual(ms.count('quad_broadcast('),4)
        self.assertIn('float4 rounded=float4(half4(v))',ms)
        self.assertNotIn('resize(feature,cappedFeature',mm)
        self.assertNotIn('resize(cappedNeural,neural',mm)
        self.assertLess(mm.index('temporal(precache)'),mm.index('temporal(prepare)'))
        self.assertIn('native_precache',ms)
        with self.assertRaises(ValueError):
            temporal.metal(src.replace('uint networkPixel=', 'uint other='),True)

    def test_complete_pairs(self):
        rows=[]
        for i in range(230):
            t=10+25000*i
            rows.append(dict(i=i,cap=2,start=t,returned=t+14000,released=t+15000,
                before=max(0,2*i-1),after=2*i,first=t+28000,second=t+40000))
        result=latency.summarize(rows,2)['performance']
        pooled=response.metrics(response.sample(rows,46,2))
        self.assertEqual((pooled['n'],pooled['real_fps'],pooled['original_ms']),(72,40,40))
        self.assertEqual(pooled['dxgi_fps'],80)
        points=[dict(p,poll=1,before_sample=0,whole=p['second']) for p in response.sample(rows,46,2)]
        self.assertEqual(pacing.describe(points)['p95_difference_ms'],1)
        with self.assertRaises(ValueError):
            pacing.describe([dict(p,poll=32) for p in points])
        with self.assertRaises(ValueError):
            response.sample([dict(row,first=row['second']) for row in rows],46,2)
        with self.assertRaises(ValueError):
            response.compare([Path('same')]*4)
        adaptive=[dict(row,budget=0) for row in rows]
        light=latency.summarize(adaptive,2,46,True)['performance']
        self.assertEqual((light['fps'],light['enabled'],light['timeouts']),(40,0,0))
        for i,row in enumerate(adaptive):
            for key in ('start','returned','released','first','second'):
                row[key]+=i*7000
            row['budget']=5000 if i%46 else 0
        self.assertEqual(latency.summarize(adaptive,2,46,True)['performance']['fps'],31.25)
        adaptive[12]['budget']=0
        with self.assertRaises(ValueError):
            latency.summarize(adaptive,2,46,True)
        self.assertEqual((result['n'],result['fps'],result['pair_ms'],result['wait_ms']),(72,40,40,1))
        for bad in [rows[:-1],rows[::-1],rows[:1]+[{**rows[1],'first':None}]+rows[2:],
                    [{**rows[0],'before':5}]+rows[1:],[{**rows[0],'second':0}]+rows[1:]]:
            with self.assertRaises(ValueError):
                latency.summarize(bad,2)
