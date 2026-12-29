"""Offline launch coverage for game-owned, standalone AMD FG imports."""

import argparse
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

project = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('fsr4env', project / 'tools/fsr4-env.py')
fsr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fsr)


class DirectFg(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.drive = self.root / 'drive_c'
        self.game = self.drive / 'Test'
        self.game.mkdir(parents=True)
        (self.root / 'dosdevices').mkdir()
        (self.root / 'dosdevices/z:').symlink_to('/')
        self.package = self.root / 'pkg'
        self.dlls = self.package / 'wine/x86_64-windows'
        self.dlls.mkdir(parents=True)
        for name in (fsr.LOADER, fsr.UPSCALER, fsr.FG):
            (self.dlls / name).write_bytes(b'adapter')
        (self.package / 'metal-fsr4.dylib').touch()
        (self.game / fsr.UPSCALER).write_bytes(b'upscaler')
        (self.game / fsr.FG).write_bytes(b'fg')
        self.wine = self.root / 'bin/wine'
        self.wine.parent.mkdir()
        self.wine.touch(mode=0o700)
        self.bundled = self.root / 'lib/wine/fg-4.0.2' / fsr.FG
        self.bundled.parent.mkdir(parents=True)
        self.bundled.touch()
        self.opts = argparse.Namespace(game=self.game, bottle=None, package=self.package,
                                       library=None, prefix_cache=True, command=['--', str(self.wine)])
        self.flags = dict(WINEPREFIX=str(self.root), GRAPHICS_BACKEND='d3dmetal')

    def launch(self, **flags):
        with patch.dict(os.environ, self.flags | flags, clear=True):
            return fsr.launch_environment(self.opts)[0]

    def test_independent(self):
        for up in '01':
            for fg in '01':
                with self.subTest(up=up, fg=fg):
                    env = self.launch(Enabled_Metal_FSR4=up, Enabled_Metal_FG=fg)
                    self.assertEqual(env["Enabled_Metal_FSR4"], up)
                    self.assertEqual(env["Enabled_Metal_FG"], fg)
                    for legacy in ("WINE_DXGI_PROXY_DLL", "WINE_DXGI_PROXY_EXE", "METAL_FSR4_FG",
                                   "METAL_FSR4_UPGRADE31"):
                        self.assertNotIn(legacy, env)
                    self.assertEqual('METAL_FSR4_LIBRARY' in env, up == '1')
                    self.assertEqual('METAL_FSR4_ORIGINAL_FG_MAP' in env, fg == '1')
                    self.assertEqual(fsr.FG in env.get('WINEDLLOVERRIDES', ''), fg == '1')
                    if fg == '1':
                        entries = env['METAL_FSR4_ORIGINAL_FG_MAP'].split('|')
                        self.assertEqual(entries[::2], list(fsr.aliases(self.game / fsr.FG, self.drive)))
                        self.assertEqual(entries[1], entries[3])
                        self.assertTrue(entries[1].endswith(fsr.ORIGINAL_FG))
                        self.assertEqual(Path(entries[1][2:].replace('\\', '/')).read_bytes(), b'fg')

    def test_mixed_bottle(self):
        self.opts.game = None
        self.opts.bottle = self.root
        self.opts.fg = True
        other = self.drive / 'Other'
        other.mkdir()
        (other / fsr.LOADER).touch()
        (other / fsr.FG).touch()
        spaces = self.drive / 'Program Files'
        spaces.mkdir()
        (spaces / fsr.FG).touch()
        env = self.launch()
        self.assertNotIn('Other', env['METAL_FSR4_ORIGINAL_FG_MAP'])
        self.assertNotIn('Program Files', env['METAL_FSR4_ORIGINAL_FG_MAP'])
        self.assertIn('Other', env['METAL_FSR4_ORIGINAL_LOADER_MAP'])
        self.assertNotIn(fsr.FG.removesuffix('.dll') + '=b,n', env['WINEDLLOVERRIDES'].split(';'))

    def test_standalone_with_spaces(self):
        self.opts.game = self.game.rename(self.drive / 'Program Files (x86)')
        self.opts.fg_only = True
        (self.opts.game / fsr.UPSCALER).unlink()
        (self.package / 'metal-fsr4.dylib').unlink()
        env = self.launch()
        self.assertEqual(env['Enabled_Metal_FSR4'], '0')
        self.assertNotIn('METAL_FSR4_ORIGINAL_LOADER_MAP', env)
        self.assertTrue(env['WINEDLLOVERRIDES'].endswith(fsr.windows_path(self.bundled) + '=n'))
        self.bundled.unlink()
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', self.launch())

    def test_fg_only_keeps_sibling_upscaler(self):
        self.opts.fg_only = True
        (self.dlls / fsr.UPSCALER).unlink()
        env = self.launch()
        self.assertIn('METAL_FSR4_ORIGINAL_FG_MAP', env)
        self.assertNotIn('METAL_FSR4_ORIGINAL_LOADER_MAP', env)
        self.assertNotIn(fsr.UPSCALER.removesuffix('.dll'), env['WINEDLLOVERRIDES'])

    def test_combined_loader_wins_over_other_folders(self):
        self.opts.fg_only = True
        engine = self.game / 'Engine'
        engine.mkdir()
        (engine / fsr.LOADER).touch()
        env = self.launch()
        self.assertIn('METAL_FSR4_ORIGINAL_LOADER_MAP', env)
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', env)

    def test_existing_adapter_and_backend_fallback(self):
        self.opts.fg = True
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', self.launch(GRAPHICS_BACKEND='dxmt'))
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', self.launch(GRAPHICS_BACKEND='mullion'))
        env = self.launch(METAL_FSR4_ORIGINAL_FG='existing')
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', env)
        self.assertEqual(env['METAL_FSR4_ORIGINAL_FG'], 'existing')
        (self.dlls / fsr.FG).unlink()
        self.assertNotIn('METAL_FSR4_ORIGINAL_FG_MAP', self.launch())


if __name__ == '__main__':
    unittest.main()
