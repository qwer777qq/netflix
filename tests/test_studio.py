import copy
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from video.workflow import studio, shortform, media, pipeline


class StudioContract(unittest.TestCase):
    def test_short_template_keeps_one_main_screen(self):
        d=shortform.template()
        self.assertEqual(d['output']['width']/d['output']['height'],9/16)
        d['sections'][0]['presenter_video']={'file':'extra.mp4','start':0}
        with self.assertRaisesRegex(ValueError,'one main screen'):shortform.validate(d)

    def test_unknown_binding_stops_before_any_generation(self):
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp);pipeline.save(r/'composition.json',shortform.template())
            d=studio.template('shortform');d['presenters']=[{'section':'missing','job':'presenter.json'}]
            pipeline.save(r/'recipe.json',d)
            with patch('video.workflow.presenter.run') as run:
                with self.assertRaisesRegex(ValueError,'Unknown'):studio.run(r/'recipe.json',r/'out')
                run.assert_not_called()
            self.assertFalse((r/'out').exists())


@unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg required')
class StudioRender(unittest.TestCase):
    def test_multicut_studio_renders_template_and_absolute_caption_times(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp)
            media.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=red:s=160x160:r=30:d=1',
                       '-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','1','-c:v','libx264','-c:a','aac',r/'clip.mp4'])
            d=shortform.template();d['output'].update(width=360,height=640,speed=2)
            s=d['sections'][0];s['screen']['file']='clip.mp4';s['captions']=[{'start':0,'end':.9,'text':'실제 결과'}]
            second=copy.deepcopy(s);second['id']='second';d['sections'].append(second)
            pipeline.save(r/'composition.json',d);pipeline.save(r/'recipe.json',studio.template('shortform'))
            result=studio.run(r/'recipe.json',r/'out')
            report=pipeline.read(result.parent/'manifest.json')
            self.assertTrue(report['qa']['passed']);self.assertFalse(report['published'])
            self.assertAlmostEqual(report['duration'],1,delta=.04)
            self.assertIn('00:00:00,500',(result.parent/'subtitles.srt').read_text(encoding='utf8'))
            im=Image.open(result.parent/'cover.png')
            self.assertGreater(im.getpixel((180,320))[0],200)
            self.assertEqual(im.getpixel((20,20)),(0,0,0))
            self.assertEqual(pipeline.read(r/'out/studio.json')['sha256'],report['sha256'])
            with self.assertRaises(FileExistsError):studio.run(r/'recipe.json',r/'out')


if __name__=='__main__':unittest.main()
