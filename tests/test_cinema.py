import copy
import shutil
import tempfile
import unittest
from pathlib import Path
from video.workflow import cinema,media,pipeline,studio,shortform,presenter,local_voice,voice_quality


class CinemaContract(unittest.TestCase):
    def test_sdr_cannot_be_mislabeled_hdr_and_upscale_is_explicit(self):
        d=cinema.template();info=dict(width=1920,height=1080,pix_fmt='yuv420p',color_primaries='bt709',color_transfer='bt709',color_space='bt709',color_range='tv')
        with self.assertRaisesRegex(ValueError,'upscale'):cinema.plan(d,info)
        d['allow_upscale']=True;d['dynamic_range']='hdr_pq'
        with self.assertRaisesRegex(ValueError,'Color mismatch'):cinema.plan(d,info)
        d['dynamic_range']='sdr';p=cinema.plan(d,info)
        self.assertTrue(p['upscaled']);self.assertFalse(p['native_4k_verified'])
        info.update(color_primaries='bt2020',color_transfer='smpte2084',color_space='bt2020nc')
        d['dynamic_range']='hdr_pq'
        with self.assertRaisesRegex(ValueError,'10/12'):cinema.plan(d,info)
        info['pix_fmt']='yuv420p10le';self.assertEqual(cinema.plan(d,info)['color']['color_transfer'],'smpte2084')

    def test_alignment_tiny_tail_tolerance_does_not_guess_timing(self):
        a={'characters':list('ab cd'),'character_start_times_seconds':[0,.1,.2,.3,.4],
           'character_end_times_seconds':[.1,.2,.3,.4,.6]}
        cues=presenter.alignment_cues(a,3,.5)
        self.assertEqual(cues[1],{'start':.3,'end':.5,'text':'cd'})
        with self.assertRaisesRegex(ValueError,'exceeds'):presenter.alignment_cues(a,3,.3)

    def test_static_card_narration_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);d=shortform.template();d['sections'][0]['screen']['kind']='image'
            d['sections'][0]['audio']={'mode':'file','file':'voice.wav','start':0,'end':None}
            pipeline.save(r/'composition.json',d);pipeline.save(r/'job.json',studio.template('shortform'))
            with self.assertRaisesRegex(ValueError,'Static card'):studio.run(r/'job.json',r/'out')
            self.assertFalse((r/'out').exists())

    def test_uninstalled_local_voices_do_not_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ('f5','chatterbox'):
                v=presenter.template()['voice'];v.update(mode=mode,text='Authorized sample',local=local_voice.template())
                self.assertFalse(local_voice.preflight(v,Path(tmp))['ready'])
                with self.assertRaisesRegex(ValueError,'no cloud fallback'):local_voice.synthesize(v,Path(tmp),Path(tmp))


@unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg required')
class CinemaRender(unittest.TestCase):
    def test_silent_voice_is_measured_not_marked_natural(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'silence.wav'
            media.run(['ffmpeg','-v','error','-f','lavfi','-i','anullsrc=r=48000:cl=mono','-t','0.4',p])
            result=voice_quality.audit(p)
            self.assertEqual(result['status'],'awaiting_listening')
            self.assertFalse(result['direct_listening']);self.assertFalse(result['waveform_modified'])
            self.assertEqual(result['levels']['sample_peak'],0)
            self.assertGreater(len(result['silence_events']),0)

    def test_real_4k_sdr_and_hdr_encode_keeps_color_audio_and_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp)
            # Synthetic test fixtures, not evidence of a photographed HDR scene.
            for mode,prim,trc,mat in [('sdr','bt709','bt709','bt709'),('hdr_pq','bt2020','smpte2084','bt2020nc'),
                                      ('hdr_hlg','bt2020','arib-std-b67','bt2020nc')]:
                source=r/(mode+'.mp4')
                media.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=320x180:r=10:d=0.3',
                           '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','0.3','-c:v','libx265','-pix_fmt','yuv420p10le',
                           '-x265-params',f'pools=2:log-level=error:colorprim={prim}:transfer={trc}:colormatrix={mat}:range=limited',
                           '-color_primaries',prim,'-color_trc',trc,'-colorspace',mat,'-color_range','tv','-c:a','aac',source])
                d=cinema.template();d.update(input=source.name,dynamic_range=mode,allow_upscale=True)
                pipeline.save(r/(mode+'.json'),d);result=cinema.render(r/(mode+'.json'),r/(mode+'-out'))
                receipt=pipeline.read(result.parent/'master.json')
                self.assertTrue(all(receipt['checks'].values()));self.assertEqual(receipt['actual']['color_transfer'],trc)
                self.assertEqual(receipt['actual']['pix_fmt'],'yuv420p10le');self.assertEqual(receipt['status'],'awaiting_review')
                self.assertFalse(receipt['direct_listening'])


if __name__=='__main__':unittest.main()
