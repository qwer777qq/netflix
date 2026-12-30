import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from video import render_service, compare_takes, prepare_insert, check_spoken_tail
from video.workflow import local_video, motion_fidelity, performance, performance_sync, sequence


def demo():
    return {"take":"shot.mp4", "origin":"camera", "visible_speech":[[.2,2.2]],
            "captions":[{"start":0,"end":1.8,"text":"A real conversation."}]}


def score(ms=0):
    return dict(face_frames=50, lip_range=.15, obscured=0, lag_ms=ms, confidence=3,
                segments=[dict(ms=ms, confidence=3)])


class PerformanceContract(unittest.TestCase):
    def test_lip_alignment_alone_cannot_establish_a_complete_sentence(self):
        self.assertTrue(check_spoken_tail.check("Hero 10","... my new HERO 10!"))
        self.assertFalse(check_spoken_tail.check("Hero 10","... my new camera"))
        self.assertFalse(check_spoken_tail.check("Hero 10","Hero 10. This is"))
        self.assertTrue(check_spoken_tail.check("여기서 열려요","문은 여기서열려요."))
        self.assertFalse(check_spoken_tail.check("여기서 열려요","문은 여기서 열려"))
        with self.assertRaises(ValueError):
            performance.validate(dict(demo(),spoken_tail="..."))
        with patch.dict(os.environ,NETFLIX_ASR_DIR=""), self.assertRaises(ValueError):
            performance.check_ending("absent","actual ending")

    def test_candidate_review_shortlist_excludes_failures_and_duplicates(self):
        rows = [dict(sha256="a",eligible=False),dict(sha256="b",eligible=True)]
        with patch.object(compare_takes,"inspect",side_effect=rows):
            self.assertEqual(compare_takes.compare(["a","b"])["passing"],[2])
        with patch.object(compare_takes,"inspect",return_value=rows[0]):
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                compare_takes.compare(["a","a"])

    def test_performance_intake_requires_provisioned_worker(self):
        from tempfile import TemporaryDirectory
        try:
            import flask
        except ImportError:
            self.skipTest("Server extras are not installed")
        with TemporaryDirectory() as tmp, patch.dict(os.environ, {"NETFLIX_ENABLE_PERFORMANCE":"0"}):
            client = render_service.create_app(Path(tmp), "t"*35).test_client()
            response = client.post("/v1/jobs", json={"kind":"performance","job":demo()},
                                   headers={"Authorization":"Bearer "+"t"*35})
            self.assertEqual(response.status_code,409)

    def test_media_and_private_config(self):
        self.assertEqual(render_service.validate({"kind":"performance","job":demo()}), {"shot.mp4":"video"})
        for update in ({"take":"../file.mp4"}, {"take":"f.mp3"}, {"sync_root":"foreign"}, {"origin":"unverified"},
                       {"credit":"bad\ncredit"}, {"visible_speech":[]}, {"visible_speech":[[0,1.5]]},
                       {"visible_speech":[[0,2],[1,4]]}, {"captions":[{}]}, {"quality":"hd"}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                render_service.validate({"kind":"performance","job":{**demo(), **update}})

    def test_correct_only_measured_offset_and_require_zero_after_encode(self):
        for delta in (-80, -40, 0, 40, 80):
            self.assertEqual(performance_sync.correction([score(delta)]), -delta)
        self.assertEqual(performance_sync.correction([score()],final=True),0)
        with self.assertRaises(ValueError):
            performance_sync.correction([score(40)],final=True)
        for rows in ([], [score(120)], [score(-40),score(40)], [dict(score(),obscured=1)],
                     [dict(score(),lip_range=0)], [dict(score(),face_frames=39)],
                     [dict(score(),segments=[dict(ms=0,confidence=.5)])],
                     [dict(score(),segments=[dict(ms=40,confidence=3)])]):
            with self.assertRaises(ValueError):
                performance_sync.correction(rows)

    def test_no_pixel_resize_or_voice_stretch(self):
        raw = demo()
        raw["captions"] = []
        args = performance.command(raw, "src.mp4", "out.mp4", -40, Path("."),
                                   {"width":3840,"height":2160,"length":3})
        text = " ".join(str(x) for x in args)
        self.assertIn("atrim=start_sample=1920",text)
        self.assertNotIn("scale=",text)
        self.assertNotIn("atempo=",text)
        self.assertNotIn("minterpolate",text)

    def test_insert_cannot_replace_speech_or_change_the_camera_clock(self):
        ids = list(range(9))
        insert = dict(file="insert.mp4",camera_frames=ids)
        job = dict(demo(),motion_insert=insert)
        self.assertEqual(performance.validate(job), {"shot.mp4":"video","insert.mp4":"video"})
        for invalid in (ids*2, ids[:-1], [0]*9, list(range(8,-1,-1)), ["0"]+ids[1:]):
            with self.assertRaises(ValueError):
                performance.validate(dict(job,motion_insert=dict(insert,camera_frames=invalid)))
        out = dict(width=3840,height=2160,fps=24)
        clip = dict(out,duration=.375,audio=False)
        with patch.object(motion_fidelity.media,"probe",return_value=clip):
            for mapping in (ids, list(range(8))+[18], list(range(94,103))):
                with self.assertRaises(ValueError):
                    motion_fidelity.inspect_insert("a","b",mapping,out,100,job["visible_speech"])
        with patch.object(motion_fidelity.media,"probe",return_value=dict(clip,audio=True)):
            with self.assertRaises(ValueError):
                motion_fidelity.inspect_insert("a","b",ids,out,100,[[1.,3.]])

    def test_frame_map_tracks_a_real_camera_clock(self):
        ids = [64,65,66,67,69,70,71,72,74]
        self.assertEqual(prepare_insert.frame_map(64,30000/1001,210,[[5.3,7]]),ids)
        self.assertEqual(prepare_insert.frame_map(14,24,50,[]),list(range(14,23)))
        for rate in (24,25,29.97,30,50,59.94,60):
            mapped = prepare_insert.frame_map(31,rate,200,[])
            self.assertEqual(len(set(mapped)),9)
            for i,index in enumerate(mapped):
                self.assertLessEqual(abs((index-31)/rate-i/24),1/rate)
        for start in (-1,43,80):
            with self.assertRaises(ValueError):
                prepare_insert.frame_map(start,30,88,[[1.5,4.]])

    def test_insert_plays_on_exact_ntsc_frames_with_audio(self):
        from tempfile import TemporaryDirectory
        import shutil
        if not shutil.which("ffmpeg"):
            self.skipTest("FFmpeg required")
        run = performance.media.run
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, clip, target = [folder/name for name in ("base.mp4","clip.mp4","out.mp4")]
            run(["ffmpeg","-v","error","-f","lavfi","-i","color=black:s=192x108:r=30000/1001:d=1",
                 "-f","lavfi","-i","sine=duration=1","-c:v","libx264","-c:a","aac",source])
            run(["ffmpeg","-v","error","-f","lavfi","-i","color=white:s=192x108:r=24",
                 "-frames:v",9,"-c:v","libx264",clip])
            ids = prepare_insert.frame_map(6,30000/1001,30,[])
            job = dict(motion_insert=dict(file=clip.name,camera_frames=ids))
            run(performance.command(job,source,target,0,folder,dict(fps=30000/1001,length=1.001)))
            raw = run(["ffmpeg","-v","error","-i",target,"-an","-vf","scale=8:8,format=gray",
                       "-fps_mode","passthrough","-f","rawvideo","-"],binary=True)
            self.assertEqual(len(raw),30*64)
            self.assertEqual([i for i,n in enumerate(raw[::64]) if n>128],ids)
            self.assertTrue(performance.media.probe(target)["audio"])

    def test_geometry_and_eyes_are_checked_independently_of_lip_timing(self):
        p = dict(head_median_px=180,detail_median=20,head_jump=[],proportion_jump=[],soft_runs=[])
        src = dict(score(),portrait=p)
        def compare(**kw):
            dst = dict(src,portrait=dict(p,**kw))
            return performance_sync.geometry([src],[dst])[0]["passed"]
        self.assertTrue(compare())
        self.assertFalse(compare(proportion_jump=[3]))
        self.assertFalse(compare(head_median_px=202))
        self.assertFalse(compare(detail_median=14))

    def test_weak_direct_generation_does_not_pass_on_noise_alone(self):
        with patch.object(sequence.media,"run",return_value=bytes([111,117])*(256*144*9//2)):
            result = sequence.native_picture_check("noisy.mp4",9)
            self.assertFalse(result["passed"])
            self.assertEqual(result["weak_frames"],list(range(9)))
        with patch.object(sequence.media,"run",return_value=b""):
            with self.assertRaises(ValueError):
                sequence.native_picture_check("incomplete.mp4",9)

    def test_reject_progressive_blur_even_when_each_frame_has_contrast(self):
        def stripes(levels):
            return b"".join(bytes([120-n,120+n])*(256*144//2) for n in levels)
        for levels, expected in (([90,80,70,60,50,40,30,20,15],False), ([70]*9,True)):
            with patch.object(sequence.media,"run",return_value=stripes(levels)):
                result = sequence.native_picture_check("test.mp4",9)
                self.assertEqual(result["weak_frames"], [])
                self.assertEqual(result["detail_collapse"], not expected)
                self.assertEqual(result["passed"], expected)

    def test_motion_guard_catches_one_local_ghost_even_on_the_bottom_edge(self):
        import numpy as np
        source = np.zeros((9,540,960), np.uint8)
        movie = source.copy()
        movie[8,-32:,-32:] = 52
        check = motion_fidelity.compare(source,movie)
        self.assertEqual(check["suspect_frames"], [8])
        self.assertFalse(check["passed"])
        self.assertTrue(motion_fidelity.compare(source,source)["passed"])
        with self.assertRaises(ValueError):
            motion_fidelity.compare(source,movie[:8])
        for bad in ([], [1, 2, 3], [-1], [9]):
            with self.assertRaises(ValueError):
                motion_fidelity.restore(None,None,None,bad,None)

    def test_source_frame_restore_is_explicit_and_needs_matching_motion(self):
        job = dict(format="landscape",quality="native_4k")
        shot = dict(prompt="Lift a product",reference_video="shot.mp4",frames=9,
                    restore_reference_frames=True)
        self.assertEqual(sequence.validate(dict(job,shots=[shot])), {"shot.mp4":"video"})
        for change in (dict(restore_reference_frames="yes"),dict(reference_video=None)):
            with self.assertRaises(ValueError):
                sequence.validate(dict(job,shots=[dict(shot,**change)]))
        with self.assertRaises(ValueError):
            sequence.validate(dict(job,quality="hd",shots=[dict(shot,frames=25)]))

    def test_opening_frame_must_be_native(self):
        from PIL import Image
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            p = Path(tmp)
            Image.new("RGB",(1920,1080)).save(p/"still.png")
            (p/"job.json").write_text(json.dumps(dict(version=1, prompt="One blue cup", first="still.png",
                                                    frames=9, width=3840, height=2176)))
            with self.assertRaisesRegex(ValueError,"UHD camera"):
                local_video.prepare(p/"job.json")

    def test_decline_hd_missing_voice_or_discontinuous_capture(self):
        v = dict(codec_type="video",width=3840,height=2160,start_time=0,
                 avg_frame_rate="25/1",nb_frames="75")
        sound = dict(codec_type="audio",start_time=0,duration=3)
        def inspect(streams,bad_timing=False):
            pts = "\n".join(str(i/25 if i!=6 or not bad_timing else .26) for i in range(75))
            with patch.object(performance.media, "run",side_effect=[json.dumps(dict(streams=streams)),pts]):
                return performance.inspect_take("take.mp4",demo())
        self.assertEqual(inspect([v,sound])[1],75)
        for streams in ([v],[dict(v,width=1920,height=1080),sound],
                        [dict(v,sample_aspect_ratio="2:1"),sound],
                        [v,dict(sound,duration=1.5)]):
            with self.assertRaises(ValueError):
                inspect(streams)
        with self.assertRaises(ValueError):
            inspect([v,sound],True)

    @patch.dict(os.environ, NETFLIX_LTX_DIR="weights")
    def test_native_grid_from_start(self):
        for fmt,grid in [("portrait",(2176,3840)),("landscape",(3840,2176))]:
            s = {"prompt":"Water flows through a fountain", "frames":9}
            job = {"quality":"native_4k","format":fmt,"shots":[s]}
            self.assertEqual(sequence.validate(job),{})
            config = sequence.request(job,s,{})
            self.assertEqual((config["width"],config["height"]),grid)
            motion = dict(s,reference_video="source.mp4")
            self.assertEqual(sequence.validate(dict(job,shots=[motion])), {"source.mp4":"video"})
            cfg = sequence.request(job,motion,{"source.mp4":Path("source.mp4")})
            self.assertEqual((cfg["width"],cfg["height"]),grid)
            self.assertEqual((cfg["steps"],cfg["reference_strength"]), (5,.92))
            for bad in ({"last":"small.png"},{"frames":49},{"reference_video":"file.mp4","frames":17},
                        {"reference_video":"file.mp4","first":"opening.png"}):
                with self.assertRaises(ValueError):
                    sequence.validate(dict(job,shots=[dict(s,**bad)]))
            for bad in ({"width":3840,"height":3840},{"extend":"tiny.mp4"},{"frames":97}):
                with self.assertRaises(ValueError):
                    local_video.validate(dict(config,**bad))
