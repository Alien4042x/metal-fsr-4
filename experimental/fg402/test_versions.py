"""Offline regression checks for SDK 2.4 Cube evidence."""
import unittest
from versions import parse
from compare_sdk import verify_log
from report import split_runs


class EvidenceTests(unittest.TestCase):
    enumeration = ('PROVIDERS FG count=1\nVERSION FG id=f600000001000002 name=4.0.2\n'
                   'PROVIDERS SWAP count=0\nPROVIDERS UPSCALE count=0\nENUM_DONE\n')
    sample = '\n'.join((
        'LOADER_SDK upscaler_headers=1001002', 'SCENE_SDK upscaler_headers=1001002',
        'model=FSR4L-i8 version=4.1.2 graph=abc',
        'DLL_NATIVE_READY own_transport=1 scene_callback=0 model=4.1.2 lazy=1 verified=1',
        'shader replacement 78/78 hr=00000000', 'FG_PACING_SWAPCHAIN query=0 version=3.1.7',
        'FG402_TRANSLATION os=22000', 'FG402_MATRIX available=1 output=1',
        'FG402_INTRINSIC enabled=1', 'FG402_VERIFIED id=f600000001000002 name=4.0.2',
        'FG401_SHARED bytes=58397248 backing=58458112 in_place=1'))

    def test_explicit_zero(self):
        self.assertEqual(parse(self.enumeration)['SWAP'], {})

    def test_incomplete_or_duplicate_probe(self):
        for line in self.enumeration.splitlines(keepends=True):
            for replacement in ('', line+line):
                with self.assertRaises(ValueError):
                    parse(self.enumeration.replace(line,replacement))
        with self.assertRaises(ValueError):
            parse(self.enumeration.replace('FG count=1','FG count=0'))

    def test_required_paths(self):
        verify_log(self.sample,True)
        for marker in self.sample.splitlines():
            with self.assertRaises(ValueError):
                verify_log(self.sample.replace(marker,''),True)
        for invalid in ('FG_GAME_FALLBACK','FG401_VERIFIED','unknown AMD shader'):
            with self.assertRaises(ValueError):
                verify_log(self.sample+'\n'+invalid,True)
        with self.assertRaises(ValueError):
            verify_log(self.sample.replace('f600000001000002','f600000081000002'),True)

    def test_reference_has_no_metal_scratch(self):
        verify_log(self.sample.split('FG401_SHARED')[0],True,reference=True)

    def test_run_order(self):
        self.assertEqual(split_runs(list('ijkabcd')), (list('ad'),list('bc')))
        self.assertEqual(split_runs(list('ijkabcdefgh')), (list('adfg'),list('bceh')))
        for names in ('ijkabc','ijkabcdef','ijkabca'):
            with self.assertRaises(ValueError):
                split_runs(list(names))


if __name__=='__main__':
    unittest.main()
