import copy
import json
import struct
import unittest
import zlib

from compare import compare, verify
from lite import BASE, digest, initializer, inspect_spv, modules, specialize


class ParserTests(unittest.TestCase):
    def test_shader(self):
        blob=struct.pack('<16I',0x07230203,0x10600,0,2,0,(5<<16)|15,5,1,ord('k'),0,
                         (6<<16)|16,1,17,64,2,1)
        key=digest(blob)[:16]
        data=zlib.compress(blob,9)
        self.assertEqual(modules(data,{key})[key],blob)
        self.assertEqual(inspect_spv(blob)['local'],[64,2,1])
        for bad in (blob[:-1],blob[:-4],blob+b'\0'*4,b''):
            with self.assertRaises(ValueError): inspect_spv(bad)
        with self.assertRaises(ValueError): modules(data[:-1],{key})
        with self.assertRaises(ValueError): modules(data,{'unrelated'})

    def test_weights(self):
        a={'initializer':{'offset':1,'size':3,'sha256':digest(b'xyz')}}
        self.assertEqual(initializer(a,False,b'axyz',b'xyzb'),b'xyz')
        for other in (b'',b'xy0',b'xyzxyz'):
            with self.assertRaises(ValueError): initializer(a,False,b'axyz',other)

    def test_specialization_fails_closed(self):
        meta={'sdot_instructions':1}
        src='reduce_add(int4(as_type<char4>(x)) * int4(as_type<char4>(y))) + z'
        self.assertEqual(specialize(src,meta),
                         'reduce_add(int4(short4(as_type<char4>(x)) * short4(as_type<char4>(y)))) + z')
        with self.assertRaises(ValueError): specialize(src.replace('char4','uchar4'),meta)


class SavedRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a,cls.b=[json.loads((BASE/(k+'.json')).read_bytes()) for k in ('direct','short')]
        cls.manifest=(BASE/'direct/graph.json').read_bytes()

    def test_pair(self):
        verify(self.a,self.manifest,31)
        verify(self.b,(BASE/'short/graph.json').read_bytes(),31)
        self.assertEqual(len(compare(self.a,self.b)),4)

    def test_missing_and_invalid_measurements(self):
        for bad in (0,-1,None,float('nan'),float('inf')):
            a=copy.deepcopy(self.a)
            a['variants']['quality']['gpu_ms'][0]=bad
            with self.assertRaises(ValueError): verify(a,self.manifest,31)
        a=copy.deepcopy(self.a)
        del a['variants']['balanced']
        with self.assertRaises(ValueError): verify(a,self.manifest,31)
        with self.assertRaises(ValueError): verify(self.a,self.manifest+b' ',31)

    def test_reject_substitutions(self):
        a=copy.deepcopy(self.a)
        a['metalFX_loaded']=True
        with self.assertRaises(ValueError): verify(a,self.manifest,31)
        b=copy.deepcopy(self.b)
        b['variants']['performance']['motion_rgba16f_sha256']='a'*64
        with self.assertRaises(ValueError): compare(self.a,b)


if __name__=='__main__':
    unittest.main()
