import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

if importlib.util.find_spec("PIL") and importlib.util.find_spec("numpy"):
    from video import cue_motion as cues
    from video import intro_workflow as flow
    from video import cue_cut
    from video.workflow import media, pipeline, screen_time
else:
    cues = None


@unittest.skipUnless(cues, "numpy and Pillow required")
class DiagramTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_cut_keeps_demo_frames_and_gaps_between_speech(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo = cues.render("inspect", root/"capture", width=960, seconds=1, fps=15)
            intro = cues.render("fan", root/"motion", width=960, seconds=2, fps=15)
            voice = root/"speech.wav"
            media.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=f=400:d=0.3",voice])
            with self.assertRaises(ValueError):
                cue_cut.speech_plan([(voice,.8),(voice,1.0)], 2)
            with self.assertRaises(ValueError):
                cue_cut.speech_plan([(voice,1.9)], 2)
            with self.assertRaises(ValueError):
                cue_cut.assemble(intro, demo, root/"long", cut=2.5)
            out = root/"edit"
            cue_cut.assemble(intro, demo, out, cut=1, voices=[(voice,0),(voice,1.5)])
            report = pipeline.read(out/"cut.json")
            self.assertEqual(report["first_demo_frame"], 15)
            self.assertEqual(report["demo_frames"], 15)
            self.assertTrue(report["passed"])
            raw = media.run(["ffmpeg","-v","error","-i",out/"cut.mp4","-vn","-ar","8000",
                             "-ac","1","-f","s16le","-"],binary=True)
            samples = cues.np.frombuffer(raw, "<i2").astype(float)
            self.assertGreater(abs(samples[:1800]).max(), 300)
            self.assertLess(abs(samples[4000:10800]).max(), 30)
            self.assertGreater(abs(samples[12100:13700]).max(), 300)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_idle_ui_is_held_until_its_recorded_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"idle.mkv"
            # Two-second gaps between UI updates. Seeking into a gap should
            # not substitute the later screen or hold it for a second time.
            media.run(["ffmpeg","-v","error","-f","lavfi","-i",
                       "color=white:s=64x64:r=1/2:d=6,drawbox=c=black:t=fill:enable='gte(t,2)'",
                       "-c:v","ffv1",source])
            args, vf = screen_time.screen_input(source, 1, 10)
            raw = media.run(["ffmpeg","-v","error",*args,"-vf",vf+",scale=4:4",
                             "-frames:v","15","-pix_fmt","gray","-f","rawvideo","-"],binary=True)
            self.assertEqual(len(raw), 15*16)
            self.assertGreater(min(raw[:10*16]), 240)
            self.assertLess(max(raw[10*16:]), 12)

    def test_six_second_local_request(self):
        job = flow.plan("fan", 6, 30, 1920)
        self.assertEqual(job["frames"], 180)
        self.assertFalse(job["audio"])
        self.assertEqual(job["hosted_submissions"], 0)
        with self.assertRaises(ValueError):
            flow.plan("other", 6, 30, 1920)
        with self.assertRaises(ValueError):
            flow.plan("fan", 6, 29.97, 1920)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_insert_preserves_audio_bottom_strip_and_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            body = root/"original.mp4"
            media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=960x540:r=15:d=3",
                       "-f", "lavfi", "-i", "sine=frequency=441:duration=3", "-c:a", "aac",
                       "-vf","format=yuv420p,setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                       "-c:v", "libx264", "-color_range", "tv", "-colorspace", "bt709",
                       "-color_primaries", "bt709", "-color_trc", "bt709", body])
            digest = media.sha256(body)
            out = root/"render"
            job = flow.run(out, "fan", seconds=1, fps=15, width=960, body=body, keep_bottom=60)
            self.assertEqual(job["status"], "edited")
            self.assertEqual(job["edit"]["replaced_frames"], 15)
            self.assertTrue(job["edit"]["technical_qa"]["passed"])
            self.assertEqual(digest, media.sha256(body))
            raw = media.run(["ffmpeg","-v","error","-i",out/"lecture.mp4","-vf","scale=32:18",
                             "-an","-pix_fmt","gray","-f","rawvideo","-"],binary=True)
            self.assertEqual(len(raw), 45*32*18)
            self.assertGreater(raw[14*32*18], 230)
            self.assertLess(raw[14*32*18+17*32], 24)
            self.assertLess(raw[15*32*18], 24)
            with self.assertRaises(ValueError):
                flow.replace_intro(body,out/"insert/diagram.mp4",root/"bad.mp4",keep_bottom=7)
            with self.assertRaises(FileExistsError):
                flow.run(out, "fan")

    def test_paths_and_timing(self):
        self.assertEqual(cues.phase(0), 0)
        self.assertEqual(cues.phase(1), 1)
        for kind in ("fan","split","inspect"):
            frames = [cues.poses(kind, cues.phase(i/100)) for i in range(101)]
            self.assertNotEqual(frames[0],frames[-1])
            for frame in frames:
                for _,x,y,angle,scale in frame:
                    self.assertTrue(310 <= x <= 1610 and 310 <= y <= 770)
                    self.assertTrue(abs(angle)<18 and 0.8<scale<=1)
        with self.assertRaises(ValueError):
            cues.phase(.5, {"timing_usable":False})
        self.assertEqual(cues.phase(.5, {"timing_usable":True, "movement_clock":[0,.8,1]}), .8)

    def test_paper_hinges_and_landing(self):
        for i in range(101):
            for points,turn in cues.paper_fold.geometry(i/100):
                self.assertTrue(0<=turn<=1)
                self.assertTrue(all(0<=z<=296 for x,y,z in points))
                self.assertAlmostEqual(points[0][1],-points[3][1])
        end = cues.paper_fold.geometry(1)
        self.assertEqual([round(sum(p[0] for p in pts)/4) for pts,_ in end],[0,382,-382])
        self.assertEqual(cues.paper_fold.frame(1,960).size,(960,540))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_silent_output_measured_replay_and_static_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            first=cues.render("fan",root/"fan",width=960,fps=15,seconds=2)
            original=media.sha256(first)
            new=cues.render("inspect",root/"inspect",reference=first,width=960,fps=15,seconds=2)
            report=pipeline.read(new.parent/"motion.json")
            self.assertEqual(report["reference"]["reference_sha256"],original)
            self.assertEqual(report["timing_source"],"measured")
            self.assertTrue(report["technical_pass"])
            self.assertFalse(report["hosted_generation"])
            self.assertFalse(report["output"]["audio"])
            self.assertEqual(report["phases"],sorted(report["phases"]))
            self.assertNotEqual(report["sha256"],original)
            with self.assertRaises(FileExistsError):
                cues.render("split",first.parent,width=960,seconds=1)
            blank=root/"blank.mp4"
            media.run(["ffmpeg","-v","error","-f","lavfi","-i","color=white:s=320x180:d=1",blank])
            with self.assertRaisesRegex(ValueError,"Static"):
                cues.render("split", root/"blocked",reference=blank)
            self.assertFalse((root/"blocked").exists())
