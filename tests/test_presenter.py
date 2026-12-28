import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from video.workflow import presenter, providers, pipeline, media, job_lock


class PresenterContract(unittest.TestCase):
    def test_generation_folder_has_one_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            with job_lock.exclusive(tmp):
                with self.assertRaisesRegex(ValueError,'locked'):
                    with job_lock.exclusive(tmp):pass
            self.assertFalse((Path(tmp)/'.generation.lock').exists())

    def test_requires_explicit_identity_and_known_engine(self):
        d=presenter.template()
        with self.assertRaisesRegex(ValueError,'consent'):presenter.validate(d)
        d['consent']=True;d['engine']['name']='muse'
        with self.assertRaisesRegex(ValueError,'Only sadtalker'):presenter.validate(d)

    def test_missing_local_weights_are_not_a_generation_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'job.json';d=presenter.template();d['consent']=True
            pipeline.save(p,d)
            r=presenter.preflight(p)
            self.assertFalse(r['ready']);self.assertFalse(r['generation_started'])
            self.assertFalse(r['higgsfield_required']);self.assertGreater(len(r['missing']),3)

    def test_cloud_request_never_changes_provider_silently(self):
        c=providers.seedance_reference('Explain this screen',['https://example.com/face.png'],'https://example.com/voice.wav')
        self.assertEqual(c['body']['audio_urls'],['https://example.com/voice.wav'])
        with self.assertRaisesRegex(ValueError,'resolution'):
            providers.seedance_reference('x',['https://example.com/i'],'https://example.com/a',resolution='4K')
        with self.assertRaisesRegex(ValueError,'HTTPS'):
            providers.seedance_reference('x',['file:///face.png'],'https://example.com/a')

    def test_uncertain_submit_reuses_identity_and_rejects_changed_payload(self):
        c=providers.seedance_reference('x',['https://example.com/i'],'https://example.com/a')
        keys=[]
        def timeout(method,path,body,key):
            keys.append(key);raise RuntimeError('timeout')
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,'opt-in'):providers.submit(c,tmp)
            self.assertFalse((Path(tmp)/'request-state.json').exists())
            for _ in range(2):
                with self.assertRaisesRegex(RuntimeError,'timeout'):providers.submit(c,tmp,allow_paid=True,transport=timeout)
            self.assertEqual(keys[0],keys[1])
            c['body']['prompt']='different'
            with self.assertRaisesRegex(ValueError,'Payload changed'):providers.submit(c,tmp,allow_paid=True,transport=timeout)

    def test_received_job_does_not_submit_again(self):
        c=providers.seedance_reference('x',['https://example.com/i'],'https://example.com/a')
        calls=[]
        def send(*args):
            calls.append(args);return {'status':'queued','request_id':'d7e6c0f3-6699-4f6c-bb45-2ad7fd9158ff'}
        with tempfile.TemporaryDirectory() as tmp:
            providers.submit(c,tmp,allow_paid=True,transport=send)
            providers.submit(c,tmp,allow_paid=True,transport=send)
            self.assertEqual(len(calls),1)
            with self.assertRaisesRegex(RuntimeError,'Unknown'):
                providers.poll(tmp,transport=lambda *a:{'status':'made_up_success'})

    @unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg required')
    def test_existing_voice_reuse_checks_artifact_and_avoids_cloud(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);out=r/'out';out.mkdir()
            media.run(['ffmpeg','-v','error','-f','lavfi','-i','anullsrc=r=16000:cl=mono','-t','0.3',r/'source.wav'])
            d=presenter.template();d['voice']['file']='source.wav'
            with patch.object(presenter,'eleven_request',side_effect=AssertionError('network forbidden')):
                a=presenter.voice(d,r,out);b=presenter.voice(d,r,out)
                self.assertEqual(a,b)
                a.write_bytes(b'tampered')
                with self.assertRaisesRegex(ValueError,'changed'):presenter.voice(d,r,out)

    def test_uncertain_paid_voice_does_not_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp);d=presenter.template();d['voice'].update(mode='elevenlabs',text='hello')
            with patch.dict('os.environ',{'ELEVENLABS_VOICE_ID':'voice123'}),patch.object(presenter,'eleven_request',side_effect=[{'name':'authorized'},RuntimeError('timeout')]) as api:
                with self.assertRaisesRegex(RuntimeError,'timeout'):presenter.voice(d,out,out)
                with self.assertRaisesRegex(ValueError,'reconcile'):presenter.voice(d,out,out)
                self.assertEqual(api.call_count,2)


if __name__=='__main__':unittest.main()
