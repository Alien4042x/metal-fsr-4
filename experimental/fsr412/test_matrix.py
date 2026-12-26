import json
import re
import tempfile
import unittest
from pathlib import Path

from compare import check_motion, compare, matrix_results, verify
from lite import BASE
from matrix import STAGES, generate
from post import SOURCES, pack, transform


class PostTests(unittest.TestCase):
    def test_fragment_layout(self):
        for k,n in ((16,16),(16,32),(32,16)):
            data=pack(list(range(k*n)),k,n)
            for i,index in enumerate(data):
                tile,lane=divmod(i//2,32)
                base_k,base_n=divmod(tile,n//8)
                row=(lane>>1&3)+(lane>>4)*4
                col=2*(lane&1)+4*(lane>>3&1)+i%2
                self.assertEqual(index,(base_n*8+col)*k+base_k*8+row)

    def test_pinned_postpass(self):
        for key in SOURCES:
            src=(BASE/'direct'/(key+'.metal')).read_text()
            with self.assertRaises(ValueError): transform(src+' ',key)
            output=transform(src,key)
            self.assertEqual(output.split('kernel void ')[1].count('reduce_add('),0)
            self.assertEqual(output.count('simdgroup_multiply_accumulate('),4)
            self.assertEqual(len(re.findall(r'rw_mlsr_output_color.write\(',output)),1)

    def test_regeneration(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name,stages in [('guarded',[]),('matrix',STAGES)]:
                root=Path(tmp)/name
                generate(BASE/'direct',root,stages)
                for f in root.iterdir():
                    self.assertEqual(f.read_bytes(),(BASE/name/f.name).read_bytes(),f.name)

    def test_reports(self):
        self.assertEqual(len(matrix_results(BASE,31)),4)
        p,a,b=[json.loads((BASE/(s+'.json')).read_bytes()) for s in ('parity','guarded','matrix')]
        repeat=json.loads((BASE/'matrix-repeat.json').read_bytes())
        verify(repeat,(BASE/'matrix/graph.json').read_bytes(),31)
        compare(a,repeat,('guarded','matrix'))
        p['variants']['performance']['matched_rgba16f'].pop()
        with self.assertRaises(ValueError): check_motion(p,a,b)


if __name__=='__main__':
    unittest.main()
