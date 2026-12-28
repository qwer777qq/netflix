import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from video import seedance, create, edit, audition, benchmark, focus
from video.workflow import local_video, pipeline, media


class MotionContracts(unittest.TestCase):
    def test_forward_motion_and_camera_reversals(self):
        def sample(dx=0.0, scale=1.0):
            return dict(background=dict(dx=dx, dy=0, zoom=scale))
        base = dict(tracking_coverage=1, displacement_per_second=0,
                    still_share=0, longest_still_s=0)
        zoom = dict(base, **benchmark.camera_stats([sample(scale=1.01)] * 8, 8))
        self.assertFalse(benchmark.review(dict(summary=zoom), "tracking"))
        self.assertIn("check_camera_drift", benchmark.review(dict(summary=zoom), "locked"))
        shake = benchmark.camera_stats([sample(0.01), sample(-0.01)] * 4, 8)
        self.assertEqual(shake["direction_reversals"], 7)
        self.assertIn("check_repeated_camera_reversals",
                      benchmark.review(dict(summary=dict(base, **shake)), "tracking"))
        self.assertEqual(benchmark.camera_stats(
            [sample(0.01), dict(background=None), sample(-0.01)], 8)["moving_pairs"], 0)

    def test_focus_timing(self):
        with self.assertRaisesRegex(ValueError, "Allow time"):
            focus.validate(dict(evidence=dict(file="proof.png", credit="source")))
        with self.assertRaises(ValueError):
            focus.validate(dict(captions=[[0, 2, "first"], [1, 3, "second"]]))

    def test_beat_instructions_reach_only_the_intended_shot(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pipeline.save(
                base / "prompt.json",
                [
                    dict(mode="tracking", preserve="one tram", avoid="glare"),
                    dict(mode="locked"),
                ],
            )
            create.plan(
                ["Approach.", "Stop."],
                base / "plan",
                "model",
                direction=base / "prompt.json",
                size=768,
            )
            a, b = [
                local_video.prepare(base / "plan" / f"shot-00{i}.json") for i in [1, 2]
            ]
            self.assertIn("one tram", a["prompt"])
            self.assertIn("glare", a["negative"])
            self.assertIn("Locked-off", b["prompt"])
            self.assertNotIn("one tram", b["prompt"])
            self.assertEqual((a["height"], a["width"]), (768, 448))

    def test_conditioning_constraints(self):
        for invalid in [
            dict(reference_strength=1),
            dict(last="a.jpg"),
            dict(extend="a.mp4"),
            dict(first="still.jpg"),
            dict(direction={"model": "private"}),
        ]:
            with self.assertRaises(ValueError):
                local_video.validate(
                    {**local_video.template(), "reference_video": "file.mp4", **invalid}
                )

    def test_direct_schema(self):
        job = dict(
            prompt="night",
            images=["https://example.org/1.jpg"],
            direction={"mode": "product"},
        )
        self.assertEqual(seedance.body(job)["model"], "dreamina-seedance-2-6-261215")
        self.assertFalse(seedance.body(job)["generate_audio"])
        for invalid in [
            dict(first="x"),
            dict(videos=["file:///clip"]),
            dict(images=["https://user:pass@example.org"]),
            dict(duration=31),
        ]:
            with self.assertRaises(ValueError):
                seedance.body({**job, **invalid})

    def test_no_post_on_ambiguous_response(self):
        requests = []

        def fail(**kwargs):
            requests.append(kwargs)
            raise TimeoutError()

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, ARK_API_KEY="fixture"),
        ):
            job = dict(prompt="test")
            with self.assertRaises(ValueError):
                seedance.run(job, tmp, transport=fail)
            with self.assertRaises(TimeoutError):
                seedance.run(job, tmp, transport=fail, allow_paid=True)
            with self.assertRaisesRegex(RuntimeError, "uncertain"):
                seedance.run(job, tmp, transport=fail, allow_paid=True)
            self.assertEqual(len(requests), 1)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
class MotionMedia(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.still = self.base / "still.mp4"
        self.action = self.base / "action.mp4"
        for file, source in [(self.still, "color=blue"), (self.action, "testsrc2")]:
            media.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    source + (":s=" if "=" in source else "=s=") + "240x160:r=24",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=48000:cl=stereo",
                    "-t",
                    "1.5",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    file,
                ]
            )

    def test_focus_renders_video_and_audio(self):
        path = self.base / "focus.json"
        pipeline.save(path, dict(video="action.mp4", audio="action.mp4",
                                 duration=0.6, cues=[[0.1, "Test"]], captions=[]))
        output = focus.run(path, self.base / "lesson")
        result = media.probe(output)
        self.assertTrue(result["audio"])
        self.assertAlmostEqual(result["duration"], 0.6, delta=0.05)

    def test_source_restored_outside_rectangle_and_interval(self):
        req = self.base / "edit.json"
        d = dict(
            source="action.mp4",
            prompt="blue",
            box=[12, 16, 128, 96],
            start=0.25,
            end=1.25,
        )
        pipeline.save(req, d)
        out = self.base / "edit"
        edit.run(req, out, self.still)
        report = pipeline.read(out / "edit.json")
        self.assertTrue(all(report["checks"].values()))
        self.assertFalse(report["generated_here"])
        pipeline.save(req, dict(d, box=[17, 0, 128, 96]))
        with self.assertRaises(ValueError):
            edit.run(req, self.base / "invalid", self.still)

    def test_audition_rejects_static_take_even_when_reference_is_static(self):
        def render(job, out):
            out.mkdir()
            target = out / "scene.mp4"
            shutil.copyfile(
                self.still if pipeline.read(job)["seed"] == 42 else self.action, target
            )
            return target

        p = self.base / "job.json"
        pipeline.save(p, dict(local_video.template(), direction=dict(mode="action")))
        result = audition.run(p, self.base / "takes", 2, self.still, render=render)
        self.assertIn("mostly_static", result["takes"][0]["flags"])
        self.assertEqual(result["shortlist"], "take-02/scene.mp4")
        self.assertEqual(result["review"], "human_review_required")
        self.assertEqual(
            audition.run(p, self.base / "bad", 1, render=render)["review"],
            "revise_motion",
        )

    def test_direct_mock_roundtrip_and_cache(self):
        calls = []

        def send(task=None, payload=None):
            calls.append(task)
            if not task:
                return {"id": "mock-123"}
            return {
                "status": "succeeded",
                "content": {"video_url": "https://example.org/private-url"},
            }

        def get(url, dest):
            shutil.copyfile(self.action, dest)

        out = self.base / "mock"
        with patch.dict(os.environ, ARK_API_KEY="fixture"):
            for _ in range(2):
                seedance.run(
                    dict(prompt="test"), out, allow_paid=True, transport=send, fetch=get
                )
        self.assertEqual(calls, [None, "mock-123"])
        self.assertNotIn("private-url", (out / "receipt.json").read_text())
