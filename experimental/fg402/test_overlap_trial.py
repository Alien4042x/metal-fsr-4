"""Offline guards for the SDK 2.4.0 scheduling trial."""
import unittest
from unittest.mock import Mock, patch
from overlap_trial import (compare_images, paired_results, renderer_code, schedule_sky,
                           trial_input, verify_adaptive, verify_prepared, verify_sky, window)


class OverlapTrialTests(unittest.TestCase):
    def test_paired_order_and_balance(self):
        labels=[trial_input(i) for i in range(384)]
        self.assertEqual(labels,[c=='B' for c in 'ABABBABA' for _ in range(48)])
        rows=[{'i':i} for i in range(384) if 8<=i%96<94]
        for blocks,bad in ((2,rows),(4,rows[:-1]),(4,rows[:1]+rows[:-1])):
            with self.assertRaises(ValueError):
                paired_results(bad,blocks)

    def test_adaptive_measurement_and_deadlines(self):
        line=' INPUT_ADAPT id=8 epoch=8 gpu_us=4000 first_us=6200 ready_us=4200 finish_us=-1 target_us=10200 wait_us=10400 budget_us=13500 left=2 late=0\n'
        capture=line+line.replace('id=8 epoch=8','id=24 epoch=24')
        self.assertEqual(verify_adaptive(capture,24,True)['early'],2)
        recovery=line.replace('finish_us=-1','finish_us=9700').replace('late=0','late=1')
        self.assertEqual(verify_adaptive(recovery,16,True)['recovered'],1)
        with self.assertRaises(ValueError):
            verify_adaptive(recovery.replace('10400','10199'),16,True)
        with self.assertRaises(ValueError):
            verify_adaptive(line,24,True)
        for bad in ('',line+line,line.replace('10200','10201'),line.replace('10400','9400'),line.replace('4200','5200'),
                    line.replace('epoch=8','epoch=7'),line.replace('4000','0')):
            with self.assertRaises(ValueError):
                verify_adaptive(bad,16,True)
        with self.assertRaises(ValueError):
            verify_adaptive(line,24,False)
        with self.assertRaises(ValueError):
            verify_adaptive(line.replace('left=2','left=3'),16,True)
        # A varying GPU timer alone does not establish an adaptive wake.
        rows=[line.replace('id=8 epoch=8',f'id={i} epoch={i}') for i in range(8,96,16)]
        rows[0]=rows[0].replace('4000','4001').replace('10200','10201')
        self.assertEqual(verify_adaptive(''.join(rows),96,True)['early'],len(rows))
        with self.assertRaisesRegex(ValueError,'after warmup'):
            verify_adaptive(''.join(rows).replace('late=0','late=1').replace('finish_us=-1','finish_us=10400'),96,True)

    def test_renderer_check_ignores_only_linker_timestamps(self):
        def image(stamp,code=b'fixture',debug=None):
            exe=Mock()
            exe.read_bytes.return_value=(bytes(60)+(64).to_bytes(4,'little')+
                b'PE\0\0'+bytes(4)+stamp+bytes(36)+bytes(4)+(debug or stamp)+bytes(4)+
                (2).to_bytes(4,'little')+bytes(8)+(140).to_bytes(4,'little')+b'RSDS'+code)
            return renderer_code(exe)
        self.assertEqual(image(b'one!'),image(b'two!'))
        self.assertNotEqual(image(b'one!'),image(b'one!',b'changed'))
        with self.assertRaises(ValueError):
            image(b'one!',debug=b'bad!')

    def test_compare_packed_frames(self):
        meta={k+'_sha256':'same' for k in ('previous','current','generated','clean_previous','clean_current')}
        def capture(data):
            return dict(triplet=data,hashes={'scene_source':'scene'})
        with patch('overlap_trial.run',return_value=capture(meta)):
            self.assertEqual(compare_images(['a','b']),meta)
            with self.assertRaises(ValueError):
                compare_images(['a','a'])
        for changed in (dict(meta,generated_sha256='different'),dict(meta,clean_current_sha256=None)):
            with patch('overlap_trial.run',side_effect=[capture(meta),capture(changed)]):
                with self.assertRaises(ValueError):
                    compare_images(['a','b'])

    def test_sky_submission_precedes_camera(self):
        log='PREINPUT_SKY 0 101\nINPUT_SAMPLE 0 Q 100 102 0 0\n'
        verify_sky(log,1)
        for bad in ('',log*2,log.replace('101','99'),log.replace('101','103'),
                    log.replace('Q','A'),log.replace('SKY 0','SKY 1')):
            with self.assertRaises(ValueError):
                verify_sky(bad,1)

    def test_preserve_work_and_reject_drift(self):
        text='s.earlySky=std::strchr("12RSW",method)!=nullptr;\n    s.skyBeforeInput();'
        changed=schedule_sky(text)
        self.assertIn("s.earlySky=method=='Q';",changed)
        self.assertEqual(changed.count('s.skyBeforeInput();'),1)
        self.assertLess(changed.index('s.skyBeforeInput();'),changed.index('PREINPUT_SKY'))
        for source in ('',text+text,text.replace('12R','12')):
            with self.assertRaises(ValueError):
                schedule_sky(source)

    def test_prepared_ranges_are_ordered(self):
        a='FG402_PREPARED first=2 count=147 frame=1\n'
        b='FG402_PREPARED first=154 count=35 frame=1\n'
        verify_prepared('',False)
        verify_prepared(a+b,True)
        verify_prepared('SCENE_AUX_TIMING frame=1 work_ms=72.0 ui_ms'+a+'=0.1\n'+b,True)
        verify_prepared('CONTINUATION_API slot=16 name=CopyTextureRegio'+a+'n\n'+b,True)
        with self.assertRaises(ValueError):
            verify_prepared('unexpected '+a+b,True)
        for bad in (a,b,b+a,a+a+b,a+b.replace('35','34')):
            with self.assertRaises(ValueError):
                verify_prepared(bad,True)
        with self.assertRaises(ValueError):
            verify_prepared(a+b,False)

    def test_unresolved_block_remains_visible(self):
        with self.assertRaises(ValueError):
            window([])
        for merged,poll in ((False,6.9),(True,.5)):
            self.assertIsNone(window([{'merged':merged,'poll':poll}]*86)['dxgi_fps'])
