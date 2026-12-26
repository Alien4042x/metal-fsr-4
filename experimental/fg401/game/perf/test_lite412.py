import unittest
import lite412

class LiteChecks(unittest.TestCase):
    profile=[('performance',1720,720)]
    sha='a'*64
    log='\n'.join(['PROFILE_PROBE_BEGIN phase=0 name=performance frame=0',
                   f'CUBE_LITE model=FSR4L-i8 version=4.1.2 graph={sha} render=1720x720 display=3440x1440 '
                   'passes=10 depth=24 rcas=0.7000 mv=1.0000,1.0000 exposure=1.0000 alpha=1 reset=1',
                   *(f'DLL_NATIVE_FRAME frame={i+1} gpu_ms=8.5' for i in range(12)),
                   'PROFILE_PROBE_END phase=0 name=performance frames=12'])

    def test_native(self):
        data=lite412.measure(self.log,self.profile,12,self.sha)
        self.assertEqual((data['native_frames'],data['median_ms'],data['performance_samples']),(12,8.5,2))

    def test_failures(self):
        for old,new in [('CUBE_LITE ','old '),('rcas=0.7000','rcas=0.0000'),
                        ('frame=2 ','frame=3 '),('gpu_ms=8.5','gpu_ms=0'),('gpu_ms=8.5','gpu_ms=nan'),
                        ('DLL_NATIVE_FRAME',''),('depth=24','FAIL DLL_NATIVE'),
                        ('PROFILE_PROBE_END','missing'),('mv=1.0000','mv=0.0006')]:
            with self.subTest(old=old,new=new),self.assertRaises(ValueError):
                lite412.measure(self.log.replace(old,new,1),self.profile,12,self.sha)

if __name__=='__main__':unittest.main()
