import wave
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from video import create, download_ltx
from video.workflow import local_video, presenter, media, pipeline, studio


class OfflineContracts(unittest.TestCase):
    def test_job_refuses_bad_temporal_geometry_and_remote_reference(self):
        for change in (dict(first="https://example.org/photo"), dict(frames=32),
                       dict(width=310), dict(steps=True), dict(extend="a.mp4", first="b.png"),
                       dict(prompt=""), dict(device="cloud"), dict(guidance=float("nan"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                local_video.validate({**local_video.template(), **change})

    def test_missing_weights_do_not_trigger_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"job.json"
            pipeline.save(f, local_video.template())
            with patch.object(download_ltx, "install", side_effect=AssertionError), self.assertRaisesRegex(ValueError, "Missing"):
                local_video.run(f, Path(tmp)/"attempt")

    def test_reference_and_voice_changes_invalidate_presenter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = presenter.template()
            job.update(image="face.png", consent=True)
            job["engine"].update(motion_reference="self.mp4")
            job["voice"]["file"]="voice.wav"
            for name in ("face.png","self.mp4","voice.wav"):
                (root/name).write_bytes(b"original")
            with wave.open(str(root/"voice.wav"), "wb") as wav:
                wav.setparams((1, 2, 16000, 16000, "NONE", ""))
                wav.writeframes(b"\x00\x00"*16000)
            pipeline.save(root/"job.json",job)
            out = root/"generated"
            out.mkdir()
            presenter.voice(job,root,out)
            h = media.sha256(root/"face.png")
            (out/"presenter.mp4").write_bytes(b"original")
            pipeline.save(out/"manifest.json",dict(image_sha256=h, motion_sha256=h, status="completed",
                                                   file="presenter.mp4",sha256=h))
            for name in ("self.mp4","voice.wav"):
                (root/name).write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError,"changed"):
                    presenter.run(root/"job.json",out)
                (root/name).write_bytes(b"original")

    def test_conflicting_continuity_stops_before_first_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)/"plan"
            recipe = create.plan(["one","two"],base,"weights",connect=True)
            second = pipeline.read(base/"shot-002.json")
            second["first"]="studio.json"
            pipeline.save(base/"shot-002.json",second)
            with patch.object(local_video,"check"), patch.object(local_video,"run") as run:
                with self.assertRaisesRegex(ValueError,"conflicts"):
                    studio.run(recipe,base/"run")
                run.assert_not_called()


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
class OfflineMedia(unittest.TestCase):
    def test_generated_silent_clips_chain_and_render_both_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            def fake_inference(job,out,temp):
                target=temp/"generated.mp4"
                media.run(["ffmpeg","-v","error","-f","lavfi","-i",
                           f"testsrc2=s={job['width']}x{job['height']}:r=24",
                           "-frames:v",str(job["frames"]),"-c:v","libx264",target])
                return target
            for kind in ("shortform","lecture"):
                with self.subTest(kind=kind), patch.object(local_video,"check"), patch.object(
                        local_video,"infer",side_effect=fake_inference) as generate:
                    root=base/kind
                    recipe=create.plan(["canal","snow"],root,"weights",kind=kind,frames=17,connect=True)
                    cfg=pipeline.read(root/"composition.json")
                    size=(360,640) if kind=="shortform" else (640,360)
                    cfg["output"].update(width=size[0],height=size[1],fps=24)
                    pipeline.save(root/"composition.json",cfg)
                    target=studio.run(recipe,root/"run")
                    self.assertTrue(pipeline.read(target.parent/"manifest.json")["qa"]["passed"])
                    scenes=root/"run/scenes"
                    first=local_video.run(root/"shot-001.json",scenes/"shot-001")
                    self.assertEqual(generate.call_count,2)
                    receipt=pipeline.read(scenes/"shot-002/scene.json")
                    self.assertEqual(receipt["inputs"]["extend"], media.sha256(first))
                    first.write_bytes(b"corrupt")
                    with self.assertRaisesRegex(ValueError,"changed"):
                        local_video.run(root/"shot-001.json",scenes/"shot-001")
