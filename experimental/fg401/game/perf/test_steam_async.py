import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent))
from steam_async import temporary_proxy, app


class ProxyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.child=self.base/'async-run'
        self.child.mkdir()
        self.proxy=self.base/'dxgi.dll'
        staged=self.child/'candidate.dll'
        self.proxy.write_bytes(b'old')
        staged.write_bytes(b'new')
        self.old=app.sha(self.proxy)
        self.new=app.sha(staged)

    def switch(self):
        return temporary_proxy(self.base,self.child,self.old,self.new)

    def test_restores_on_exception(self):
        inode=self.proxy.stat().st_ino
        with self.assertRaises(TimeoutError),self.switch():
            self.assertEqual(self.proxy.read_bytes(),b'new')
            self.assertTrue((self.child/'enable').is_file())
            raise TimeoutError
        self.assertEqual(self.proxy.stat().st_ino,inode)
        self.assertFalse(any(self.child.iterdir()))

    def test_refuses_drift(self):
        self.proxy.write_bytes(b'other')
        with self.assertRaises(ValueError),self.switch():
            self.fail()
        self.assertEqual(self.proxy.read_bytes(),b'other')

    def test_retains_concurrent_change(self):
        with self.assertRaises(ValueError),self.switch():
            self.proxy.write_bytes(b'other')
        self.assertEqual(self.proxy.read_bytes(),b'other')
        self.assertEqual((self.child/'original.dll').read_bytes(),b'old')
        self.assertFalse((self.child/'enable').exists())
