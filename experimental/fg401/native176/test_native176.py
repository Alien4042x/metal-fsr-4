"""Offline selector and measurement validation. Uses the locally disassembled shader."""
from pathlib import Path
import sys
import unittest

from benchmark import analyze
from generate import Resident, chains, TailGenerator, DIRECT, sha
from structured import convert


class Tests(unittest.TestCase):
    def test_schedule(self):
        capture = """DEVICE Test GPU
COMPILED reference width=32 shared=3072
COMPILED resident width=32 shared=3072
INPUT scratch=232915648 weights=10657152 constants=1472 changed=2
CHECK A different_amd=0 different_native=0
CHECK B different_amd=0 different_native=0
"""
        for i,k in enumerate('ABBABAAB'*7):
            ms=80 if i<8 else 4 if k=='A' else 3
            capture+=f'SAMPLE {i} {k} warm={int(i<8)} gpu_ms={ms}.000000000\n'
        capture+='PASS pass=176 comparisons=56 timed=48\n'
        result=analyze(capture)
        self.assertEqual(result['median_reduction_percent'],25)
        self.assertEqual(result['block_savings_ms'],[1]*6)
        for before,after in [('changed=2','changed=0'),('PASS','FAIL'),('different_amd=0','different_amd=1'),
                             ('different_native=0','different_native=1'),('SAMPLE 11 A','SAMPLE 11 B'),
                             ('SAMPLE 52','SAMPLE 51'),('4.000000000','0.000000000'),
                             ('COMPILED resident','MISSING'),('warm=1','warm=0')]:
            with self.subTest(before=before),self.assertRaises(ValueError):
                analyze(capture.replace(before,after))

    def test_control_flow(self):
        original = TailGenerator(shader.read_text().rstrip("\0"), 176).generate()
        result = convert(original)
        self.assertEqual(sha(result.encode()), DIRECT)
        self.assertNotIn("switch (pc)", result)
        for token in ("simdgroup_multiply_accumulate(", "simdgroup_barrier(", "atomic_compare_exchange_"):
            self.assertGreater(original.count(token), 0)
            self.assertEqual(original.count(token), result.count(token))
        for old, new in [("3382u : 6139u", "6139u : 3382u"), ("case 10705u", "case 10708u"),
                         ("case 11003u", "case 99003u"), ("v10704 ?", "bad ?")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                convert(original.replace(old, new))

    def test_consumer(self):
        text=shader.read_text()
        g=Resident(text)
        self.assertEqual([len(c) for c in chains(g)],[18,18])
        first=g.sequences[g.runs[0][0]]
        use=next(c['result'] for c in first['calls'] if c['phase']==2)
        g.lines.append('  %other = add i32 '+use+', 1')
        self.assertEqual([len(c) for c in chains(g)],[17,18])
        g.lines.pop()
        g.block_for_line[g.runs[0][0]]=-1
        self.assertEqual([len(c) for c in chains(g)],[17,18])
        g.block_for_line[g.runs[0][0]]=g.block_for_line[g.runs[0][1]]
        first['matrix_opcode']=5
        self.assertEqual([len(c) for c in chains(g)],[17,18])


if __name__=='__main__':
    shader=Path(sys.argv.pop(1))
    unittest.main()
