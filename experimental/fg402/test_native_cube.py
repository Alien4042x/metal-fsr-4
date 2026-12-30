"""Offline tests for Cube dimensions and private candidate staging."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import native_cube as cube


class SizeTests(unittest.TestCase):
    def test_fg_display_bounds(self):
        for size in ((1280, 720), (1366, 768), (3440, 1440), (3840, 2160)):
            self.assertFalse(cube.outside_fg_model(cube.sizes(size, None)))
        for size in ((1278, 720), (1280, 702), (1921, 1080), (1920, 1081)):
            self.assertTrue(cube.outside_fg_model(cube.sizes(size, None)))

    def test_sizes(self):
        for output, render, expected in (('3440x1440', None, '1720x720'),
                                         ('3840x2160', None, '1920x1080'),
                                         ('2560x1440', '1706x960', '1706x960')):
            env = cube.sizes(cube.dimensions(output), render and cube.dimensions(render))
            line = f'READY direct_ffx_cube output={output} render={expected} provider=original31\n'
            self.assertEqual(cube.check_sizes(line, env), dict(output=output, render=expected))
            for bad in ('', line * 2, line.replace(output, '1x1'), line.replace(expected, '0x0')):
                with self.assertRaises(ValueError):
                    cube.check_sizes(bad, env)

    def test_invalid_sizes(self):
        for value in ('0x1440', '-1x4', '1920', '1920x1080x2', '1920x1080 '):
            with self.assertRaises(argparse.ArgumentTypeError):
                cube.dimensions(value)
        for size, render in (((31, 24), None), ((3840, 2161), None), ((1920, 1080), (1921, 960))):
            with self.assertRaises(ValueError):
                cube.sizes(size, render)


class StageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.wine = self.base / 'source'
        self.pkg = self.wine / 'lib/wine/fg-4.0.2'
        self.out = self.base / 'work'
        self.out.mkdir()
        self.candidate = self.base / 'candidate'
        self.release = self.base / 'release/lib'
        self.args = argparse.Namespace(candidate=self.candidate, runtime=self.wine, ntdll=None, direct=None,
                                       omit_metal=False, standalone_316=None, build_only=False)
        for directory, files in (
                (self.wine / 'bin', ('wine', 'wineserver')),
                (self.wine / 'lib/wine/aarch64-windows', ('ntdll.dll', cube.LOADER)),
                (self.pkg, ('metal-fg.dylib', 'dxgi.dll')),
                (self.release, ('metal-fsr4.dylib',)),
                (self.release / 'wine/fg-4.0.2', ('amdxc64.dll', cube.FG, 'metal-fg.dylib')),
                (self.candidate, ('ntdll.dll', 'dxgi.dll', 'metal-fg.dylib')),
                (self.base / 'signedbin', (cube.FG, cube.LOADER)),
                (self.base / 'scene', ('scene_ffx_gamepath.hlsl', 'amd_fidelityfx_upscaler_dx12.dll',
                                       'dxcompiler.dll', 'dxil.dll'))):
            directory.mkdir(parents=True, exist_ok=True)
            for name in files:
                (directory / name).write_bytes(str(directory).encode())
        (self.candidate / cube.LOADER).write_bytes(bytes(64) + b'Wine builtin DLL\0')

    def stage(self):
        def clone(command, check):
            self.assertEqual(command, ['/bin/cp', '-cR', self.wine, self.out / 'runtime'])
            self.assertTrue(check)
            shutil.copytree(command[2], command[3], symlinks=True)
        with patch.object(cube, 'ROOT', self.base), patch.object(cube, 'SDK', self.base), \
                patch.object(cube, 'build'), patch.object(cube.subprocess, 'run', clone):
            return cube.stage(self.out, self.args, dict(scene=self.base / 'scene'))

    def test_candidate_precedence_and_release_fallback(self):
        staged = self.stage()
        lib = self.out / 'runtime/lib'
        for source, target in ((self.candidate, lib / 'wine/fg-4.0.2/metal-fg.dylib'),
                               (self.release, lib / 'metal-fsr4.dylib')):
            data = (source / target.name).read_bytes()
            self.assertEqual(target.read_bytes(), data)
            self.assertEqual(staged[target.name]['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual((lib / 'wine/aarch64-windows' / cube.LOADER).read_bytes(),
                         (self.candidate / cube.LOADER).read_bytes())
        self.assertEqual((self.pkg / 'metal-fg.dylib').read_bytes(), str(self.pkg).encode())

    def test_candidate_sdk_pair_wins(self):
        pair = self.candidate / 'fg-4.0.2'
        pair.mkdir()
        for name in ('amdxc64.dll', cube.FG):
            (pair / name).write_bytes(name.encode())
        staged = self.stage()
        for name in ('amdxc64.dll', cube.FG):
            self.assertEqual(staged[name]['sha256'], hashlib.sha256(name.encode()).hexdigest())
            self.assertEqual((self.out / 'runtime/lib/wine/fg-4.0.2' / name).read_bytes(), name.encode())

    def test_partial_pair_does_not_fall_back(self):
        pair = self.candidate / 'fg-4.0.2'
        pair.mkdir()
        (pair / 'amdxc64.dll').write_bytes(b'candidate')
        with self.assertRaisesRegex(ValueError, 'invalid library'):
            self.stage()

    def test_omit_removes_preinstalled_library_in_copy(self):
        self.args.omit_metal = True
        self.assertNotIn('metal-fg.dylib', self.stage())
        self.assertFalse((self.out / 'runtime/lib/wine/fg-4.0.2/metal-fg.dylib').exists())
        self.assertTrue((self.pkg / 'metal-fg.dylib').is_file())

    def test_bad_candidate_does_not_fall_back(self):
        (self.candidate / 'metal-fsr4.dylib').symlink_to(self.base / 'missing')
        with self.assertRaisesRegex(ValueError, 'invalid library'):
            self.stage()

    def test_linked_package_is_rejected(self):
        saved = self.pkg.rename(self.base / 'outside')
        self.pkg.symlink_to(saved)
        with self.assertRaisesRegex(ValueError, 'private FG package'):
            self.stage()
        self.assertTrue((saved / 'metal-fg.dylib').is_file())


if __name__ == '__main__':
    unittest.main()
