import unittest
from swap import inventory,lead


class SwapTests(unittest.TestCase):
    log = ('FG_PACING_SWAPCHAIN query=0 version=3.1.7\n'
           'SWAP_LIST rc=0 count=1 active=000000000000000a abi=1000000\n'
           'SWAP_READ rc=0 count=1\n'
           'SWAP_OPTION id=000000000000000a name=3.1.7\n'
           'SWAP_LIMIT desc=00000000 buffers=2 flags=0 latency_hr=00000000 max=1\n')

    def test_inventory(self):
        self.assertEqual(inventory(self.log)['max_latency'],1)
        self.assertIsNone(inventory(self.log.replace('latency_hr=00000000','latency_hr=80004001'))['max_latency'])
        self.assertEqual(inventory(self.log.replace('max=1','max=0'))['max_latency'],0)
        for before,after in [('rc=0','rc=1'),('count=1','count=0'),('count=1','count=2'),
                             ('name=3.1.7','name=4.0.0'),('SWAP_READ',''),('abi=1000000','abi=0')]:
            with self.assertRaises(ValueError):
                inventory(self.log.replace(before,after))
        with self.assertRaises(ValueError):
            inventory(self.log+self.log)

    def test_tuning(self):
        for name in ('set-a','set-b','fence'):
            env={'METAL_FG_AMD_PACING':name}
            log=self.log+f'FG_PACING mode={name} rc=0\n'
            self.assertEqual(lead.latency.pacing(log,env,name),'3.1.7')
            with self.assertRaises(ValueError):
                lead.latency.pacing(log.replace('rc=0','rc=1'),env,name)
            with self.assertRaises(ValueError):
                lead.latency.pacing(log,{},name)

    def test_waitable_requires_every_signal(self):
        from waitable import verify
        log='SWAP_WAITABLE signals=384 wait_us=768000\n'
        desc=dict(max_latency=1,flags='40')
        self.assertEqual(verify(log,desc,384),2)
        for bad in ('',log+log,log.replace('384','383')):
            with self.assertRaises(ValueError):
                verify(bad,desc,384)
        with self.assertRaises(ValueError):
            verify(log,dict(max_latency=1,flags='0'),384)

    def test_balanced_method_blocks(self):
        from swap import camera
        for method,expected in [('A','AAAA'),('Q','QQQQ'),('AAQQ','AAQQ'),('QQAA','QQAA')]:
            self.assertEqual(camera.schedule(method),expected)
        for method in ('','AQQA','AQAQ','AAQ','AQQQ'):
            with self.assertRaises(ValueError):
                camera.schedule(method)
