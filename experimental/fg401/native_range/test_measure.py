"""Use archived single-pass logs to exercise range parsing without GPU work."""
import re
from pathlib import Path
import sys
import unittest

from measure import dx,metal,hybrid,PSOS


class Checks(unittest.TestCase):
    def rejects(self, fn, text, changes):
        for old,new in changes:
            self.assertIn(old,text)
            with self.subTest(old=old), self.assertRaises(ValueError):
                fn(text.replace(old,new,1))

    def test_metal(self):
        rows=['RANGE DEVICE Test']
        rows.extend(f'RANGE PSO {k} {i} width=32' for k in 'AB' for i in PSOS)
        rows.extend(f'RANGE CHECK {k} pre176=0' for k in 'AB')
        for s in native.splitlines():
            if s.startswith('SAMPLE '):
                rows.append('RANGE '+s+' wall_ms=1000.000 different=0')
        rows.append('RANGE PASS first=168 last=176 verified=56 timed=48')
        log='\n'.join(rows)
        report=metal(log)
        self.assertEqual(len(report['block_savings_ms']),6)
        self.assertEqual(report['base']['gpu_ms']['n'],24)
        self.rejects(metal,log,[('SAMPLE 0','SAMPLE 1'),('pre176=0','pre176=1'),('different=0','different=1'),
                  ('PSO A 171','PSO A 172'),('warm=1','warm=0'),('width=32','width=16'),
                  ('wall_ms=1000.000','wall_ms=0.000'),('PASS','FAIL'),('timed=48','timed=0')])

    def test_bridge(self):
        rows=['HYBRID DEVICE Test',next(s for s in old.splitlines() if 'ID3D12GraphicsCommandListMPL::SetMarker' in s),
              'HYBRID READY hz=1000000000 first=168 last=176 bytes=232915648',
              'HYBRID METAL device=Test pipelines=9 transfer=16777216',
              'HYBRID CHECK dx12_pre176=0 metal_pre176=0']
        for s in native.splitlines():
            if s.startswith('SAMPLE '):
                row=s.split(' gpu_ms=')[0]
                ms='20.0 metal_ms=0.0' if ' A ' in s else '10.0 metal_ms=8.0'
                rows.append(f'HYBRID {row} wall_ms={ms} different=0')
        rows.append('HYBRID PASS verified=56 timed=48')
        log='\n'.join(rows)
        report=hybrid(log)
        self.assertEqual(report['net_savings'],dict(ms=10.0,percent=50.0))
        self.assertEqual(report['block_savings_ms'],[10.0]*6)
        self.rejects(hybrid,log,[('SAMPLE 0','SAMPLE 3'),('pipelines=9','pipelines=8'),('different=0','different=1'),
                  ('metal_ms=8.0','metal_ms=11.0'),('metal_ms=0.0','metal_ms=1.0'),('16777216','0'),
                  ('metal_pre176=0','metal_pre176=1'),('dx12_pre176=0','dx12_pre176=1'),
                  ('[D3DMetal:', '[absent:'),('PASS','FAIL')])

    def test_dx(self):
        lines=[]
        for s in old.splitlines():
            if not s.startswith('DX176 '):
                lines.append(s)
                continue
            s=s.replace('DX176 ','DXRANGE ').replace('grid=14,90,1','first=168 last=176')
            if 'SAMPLE' in s:
                s+=' upload_ms=2.000 readback_ms=3.000'
            lines.append(s)
            if ' READY ' in s:
                lines.append('DXRANGE CHECK pre176=0')
        log='\r\n'.join(lines)
        result=dx(log)
        self.assertEqual(result['copy_pair_ms']['median'],5.)
        self.assertEqual(result['gpu_ms']['n'],24)
        self.assertTrue(result['d3dmetal_marker'])
        self.rejects(dx,log,[('hz=1000000000','hz=0'),('first=168','first=169'),('different=0','different=1'),
                      ('pre176=0','pre176=1'),('upload_ms=2','upload_ms=0'),('readback_ms','missing'),
                      ('SAMPLE i=8 ','SAMPLE i=9 '),('timed=24','timed=23'),
                      (re.search(r'start=\d+',log)[0],'start=0')])


if __name__=='__main__':
    native=Path(sys.argv.pop(1)).read_text()
    old=Path(sys.argv.pop(1)).read_text(errors='replace')
    unittest.main()
