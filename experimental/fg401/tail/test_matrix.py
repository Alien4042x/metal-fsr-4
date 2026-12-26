"""Matrix layout, conversion, FP8 tie handling and rejection tests."""
from collections import Counter
import unittest
import numpy as np
import matrix
import probe


class MatrixTests(unittest.TestCase):
    def test_addressing(self):
        for size,stride in ((1,16),(1,32),(1,64),(2,32),(2,48),(2,64),(2,128)):
            for transposed in (False,True):
                seen=set()
                for lane in range(32):
                    for slot in range(8):
                        flat=slot*32+lane
                        r,c=divmod(flat,16)
                        old=(c*stride+r*size if transposed else r*stride+c*size)
                        rb,cb=r//8*8,c//8*8
                        major,minor=(cb,rb) if transposed else (rb,cb)
                        origin=major*(stride//size)+minor
                        element=((c%8)*(stride//size)+r%8 if transposed else
                                 (r%8)*(stride//size)+c%8)
                        self.assertEqual((origin+element)*size,old)
                        seen.add(old)
                self.assertEqual(len(seen),256)

    def test_rounding(self):
        # Original integer shift path around all eight E4M3 subnormal boundaries.
        b=((np.arange(8,dtype=np.float32)+.5)/512).view(np.uint32)
        bits=np.concatenate([b-1,b,b+1,np.array([0,1,0x3c7fffff],np.uint32),
                             np.arange(0,0x3c800000,2347,dtype=np.uint32)])
        e=bits>>23
        shift=np.clip(141-e,1,24)
        sig=(bits&0x7fffff)|0x800000
        q=sig>>shift
        rem=sig&((1<<shift)-1)
        half=1<<(shift-1)
        orig=np.where(e<117,0,q+((rem>half)|((rem==half)&((q&1)!=0))))
        np.testing.assert_array_equal(orig,np.rint(bits.view(np.float32)*512))
        self.assertEqual(orig[8:16].tolist(),[0,2,2,4,4,6,6,8])

    def test_shaders(self):
        folder=probe.OUT/'tail'
        self.assertEqual(matrix.generate(folder,verify=True),Counter(mma=4024,A=3480,B=3008))
        self.assertEqual(len(probe.tail_files('matrix')),86)
        self.assertEqual(len(set(probe.tail_files('middle'))),128)
        self.assertEqual(len(probe.PREFETCH),16)
        self.assertEqual(set(matrix.PINS),{*probe.STEM_MATRIX,*range(57,82,2),*range(86,107,2),*probe.MIDDLE_MATRIX,*range(154,189,2)})
        src=(folder/'loops/154.metal').read_text()
        with self.assertRaises(ValueError):matrix.convert(154,src+' ')
        src=(folder/'matrix/154.metal').read_text()
        self.assertNotIn('atomic_compare_exchange',src)
        self.assertIn('24, ulong2(0), true',src)
        self.assertNotIn('mmaA[((((',src)
        self.assertNotIn('mmaB[((((',src)
        self.assertIn('fg401_canonical(fg401_encode_fp8',(folder/'matrix/158.metal').read_text())


if __name__=='__main__':unittest.main()
