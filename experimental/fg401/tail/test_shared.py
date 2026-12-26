"""Verify the in-place pipeline manifests and fail closed on stale Metal programs."""
from pathlib import Path
import tempfile
import unittest
import prepare
import probe


class SharedTests(unittest.TestCase):
    def test_manifest(self):
        def programs(mode):
            names=probe.tail_files(mode)
            self.assertEqual(len(names),183)
            self.assertEqual(names[0],'tail.dylib')
            return {int(Path(name).stem):name for name in names[1:]}
        shared=programs('shared')
        fast=programs('fast')
        self.assertEqual(set(shared),{*range(2,149),*range(154,189)})
        self.assertEqual(shared,programs('stem'))
        self.assertEqual(set(fast),set(shared))
        changed={p for p in shared if shared[p]!=fast[p]}
        self.assertEqual(changed,{156,166,176,186,188})
        for p in changed:
            self.assertEqual(fast[p],f'fast/{p}.metal')
            self.assertEqual(shared[p],f'tiles/{p}.metal')

    def test_program_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'tiles').mkdir()
            for p in probe.FAST:
                f=Path('tiles')/f'{p}.metal'
                (root/f).write_bytes((probe.OUT/'tail'/f).read_bytes())
            prepare.generate_fast(root)
            prepare.generate_fast(root,verify=True)
            selected=root/'fast/176.metal'
            selected.write_bytes(selected.read_bytes()+b' ')
            with self.assertRaises(ValueError):
                prepare.generate_fast(root,verify=True)
            with self.assertRaises(ValueError):
                (root/'tiles/156.metal').write_bytes(b'wrong input')
                prepare.generate_fast(root)


if __name__=='__main__':
    unittest.main()
