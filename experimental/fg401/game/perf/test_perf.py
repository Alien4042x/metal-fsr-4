"""Tests for pinned graph transformations, counter ranges and fail-closed timing evidence."""
import sys
from pathlib import Path
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
import convolution, round176, pass_ticks, compare, cube
from overlap_report import generation_interval, timings


class PerfTest(unittest.TestCase):
    def test_isolated_variant(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=cube.probe.OUT) as tmp:
            lib,hashes=cube.stage(Path(tmp),['conv','round','late'])
            self.assertEqual(len(hashes('fast')),182)
            self.assertTrue(lib.is_file())
            self.assertNotEqual(lib.resolve(),cube.app.TAIL.resolve())
            for name,module in [('tiles/154.metal',convolution),('fast/176.metal',round176),('fast/188.metal',compare.late)]:
                self.assertEqual((lib.parent/name).read_text(),module.convert(module.SOURCE.read_text()))

    def test_padding(self):
        src=convolution.SOURCE.read_text()
        dst=convolution.convert(src)
        self.assertEqual(dst.count('k<8; k+=8'),36)
        self.assertEqual(dst.count('k<16; k+=8'),36)
        self.assertEqual(dst.replace('k<8; k+=8','k<16; k+=8'),src)
        with self.assertRaises(ValueError):
            convolution.convert(src+' ')

    def test_rounding(self):
        src=round176.SOURCE.read_text()
        dst=round176.convert(src)
        self.assertEqual(dst.count('round_e4m3_bits(as_type<float>'),120)
        self.assertEqual(src.count(', false));'),dst.count(', false));'))
        with self.assertRaises(ValueError):
            round176.convert(src+' ')
        # Check both signs and the adjacent FP32 values at every E4M3 midpoint.
        vals=np.array([i/512 if i<8 else (8+i%8)*2.**(i//8-10) for i in range(127)],dtype=np.float32)
        mid=(vals[1:]+vals[:-1])/2
        x=np.concatenate([vals,mid,np.nextafter(mid,np.float32(0)),
                          np.nextafter(mid,np.float32(512)),np.array([449.,65504.],dtype=np.float32)])
        x=np.concatenate([x,-x])
        bits=x.view(np.uint32)
        mag=bits&0x7fffffff
        normals=np.minimum(0x43e00000,(mag+0x7ffff+((mag>>20)&1))&0xfff00000)
        small=np.rint(np.minimum(abs(x),1/64)*512)/512
        got=np.where(mag<0x3c800000,small.view(np.uint32),normals)|(bits&0x80000000)
        distance=np.abs(np.abs(x.astype(np.float64))[:,None]-vals[None,:])
        ties=distance==distance.min(axis=1)[:,None]
        index=np.argmin(np.where(ties,np.arange(127)%2,2),axis=1)
        expected=np.copysign(vals[index],x)
        np.testing.assert_array_equal(got,expected.view(np.uint32))

    def test_timestamp(self):
        text=''.join(f'CUBE_PASS frame={i} first={p} ticks='+','.join(['5']*n)+'\n'
                     for i in range(2,32,4) for p,n in [(2,147),(154,35)])
        self.assertEqual(len(pass_ticks.parse(text,8)),16)
        for bad in (text[:-2],text+text,text.replace('ticks=5','ticks=0'),text.replace('first=154','first=2')):
            with self.assertRaises(ValueError):
                pass_ticks.parse(bad,8)

    def test_full_time(self):
        a=dict(seq='1',id='0',prepare='1000',dispatch='1500',recorded='1800')
        b=dict(seq='1',id='0',begin='2000',end='11000')
        self.assertEqual(generation_interval(a,b)['fg_full'],10)
        for change in (dict(seq='2'),dict(id='2'),dict(prepare='0'),dict(dispatch='999'),dict(recorded='2100')):
            with self.assertRaises(ValueError):
                generation_interval({**a,**change},b)
        with self.assertRaises(KeyError):
            generation_interval({},b)
        with self.assertRaises(ValueError):
            compare.build_hash(b'')

    def test_older_trace(self):
        pilot=Path(__file__).resolve().parents[4]/'.local/hud-probe/kcd2-fg401/overlap/pilot'
        if not pilot.exists():
            self.skipTest('no older trace')
        with self.assertRaisesRegex(ValueError,'missing SDK intervals'):
            timings(pilot,10,False,full=True)
