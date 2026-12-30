import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from video import render_service
from video.workflow import lecture, sequence, showhost, showhost_layout, showhost_prompts, showhost_render


class ShowhostContract(unittest.TestCase):
    def test_round_trip_fallback_does_not_render_an_unapproved_action(self):
        raw = showhost.template()
        raw["shots"][3].update(action="Invent a price", heading="Invent a price")
        raw["facts"]["handle"]["text"] = "Invent a price"
        job, q = showhost.compile_plan(raw)
        self.assertEqual(q[0]["resolution"], "operator_review")
        self.assertEqual(job["shots"][3]["view"], "host")
        self.assertEqual(q[0]["resume_frame"], 375)
        self.assertNotIn("insert", job["shots"][3])
        for content in showhost_prompts.scripts(job, job["shots"]).values():
            self.assertNotIn("Invent a price", content)
            self.assertIn(showhost.HANDOFF, content)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            showhost.write_plan(job, q, path)
            showhost.check_dialogue(job, path/"subtitles.srt")
            raw["facts"]["handle"]["approved"] = True
            different, _ = showhost.compile_plan(raw)
            with self.assertRaisesRegex(ValueError, "cue 4"):
                showhost.check_dialogue(different, path/"subtitles.srt")

    def test_no_qa_required_for_other_topics(self):
        raw = showhost.template()
        raw["shots"] = [raw["shots"][i] for i in [0, 1, 5]]
        raw["shots"][1].update(view="duet", insert={"file": "example.mov", "start": 1})
        raw["theme"] = {"accent": "#F8E0A2"}
        job, q = showhost.compile_plan(raw)
        self.assertEqual(q, [])
        self.assertEqual(job["theme"]["accent"], "#F8E0A2")
        self.assertEqual(sum(s["frames"] for s in job["shots"]), 500)
        self.assertEqual(showhost_layout.output(job)["width"], 2160)
        self.assertEqual(showhost_render._box((0, 0, 2000, 1000), (480, 270), 2, True)[2:], [480, 270])

    def test_reject_order_overlap_fake_proof_and_unverified_source(self):
        for change in (lambda j: j["shots"][4].update(role="feature"),
                       lambda j: j["shots"][1].update(end=3),
                       lambda j: j["facts"]["handle"].update(approved=True, source=""),
                       lambda j: j["shots"][2].update(insert={"scene_job": "fake.json", "start": 0}),
                       lambda j: j["shots"][2]["insert"].update(crop=[1, 0, 20, 20]),
                       lambda j: j["theme"].update(background="invalid")):
            raw = showhost.template()
            change(raw)
            with self.assertRaises(ValueError):
                showhost.compile_plan(raw)

    def test_safety_area_and_frozen_visual(self):
        j, _ = showhost.compile_plan(showhost.template())
        s = j["shots"][0]
        s["protect"] = [[0, 1380, 1080, 350]]
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "protected"):
                showhost_layout.graphics(j, s, lecture.font_path(j, Path(folder)), folder, 1)
        with patch.object(showhost_render.media, "run", return_value=bytes(6*96*54)):
            with self.assertRaisesRegex(ValueError, "static"):
                showhost_render.motion(Path("still.mp4"), 0, 1)


class ServiceContract(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.api = render_service.create_app(self.root, "t"*40).test_client()
        self.headers = {"Authorization": "Bearer "+"t"*40}

    def test_auth_isolation_and_server_only_configuration(self):
        self.assertEqual(self.api.post("/v1/jobs").status_code, 401)
        self.assertEqual(self.api.get("/v1/jobs/"+"0"*64, headers=self.headers).status_code, 404)
        with patch.dict(os.environ, {"NETFLIX_ENABLE_LTX": "0"}):
            r = self.api.post("/v1/jobs", json={"kind": "sequence", "job": sequence.example()}, headers=self.headers)
            self.assertEqual(r.status_code, 409)
        for key in ["python", "model_dir", "command"]:
            j = sequence.example()
            j["shots"][0][key] = "untrusted"
            with self.assertRaises(ValueError):
                sequence.validate(j)
        raw = showhost.template()
        for data in [{"host": "../host.mp4"}, {"font": "private.ttf"}, {"host": "https://example.org/media.mp4"}]:
            with self.assertRaises(ValueError):
                render_service.validate({"kind": "showhost", "job": {**raw, **data}})

    def test_no_partial_results_or_duplicate_claims(self):
        j = showhost.template()
        def post():
            return self.api.post("/v1/jobs", headers=self.headers, data={
                "request": json.dumps({"kind": "showhost", "job": j}),
                "asset": [(io.BytesIO(b"xxxxftypmock"), n) for n in ("host.mp4", "handle.mp4")]})
        uid = post().json["id"]
        self.assertEqual(post().json["id"], uid)
        with patch.object(showhost_render, "render", side_effect=ValueError("bad media")) as renderer:
            self.assertTrue(render_service.worker_once(self.root))
            self.assertFalse(render_service.worker_once(self.root))
            renderer.assert_called_once()
        base = "/v1/jobs/"+uid
        self.assertEqual(self.api.get(base, headers=self.headers).json["state"], "failed")
        self.assertEqual(self.api.get(base+"/files/final.mp4", headers=self.headers).status_code, 404)
        self.assertEqual(self.api.get(base+"/files/job.json", headers=self.headers).status_code, 404)

    def test_continuity_contract(self):
        j = sequence.example()
        self.assertEqual(sequence.validate(j), {})
        with patch.dict(os.environ, {"NETFLIX_LTX_DIR": str(self.root)}):
            job = sequence.request(j, j["shots"][1], {}, self.root/"prior.mp4")
            self.assertTrue(job["extend"].endswith("prior.mp4"))
        j["shots"][1]["first"] = "another.png"
        with self.assertRaises(ValueError):
            sequence.validate(j)

    def test_reference_assets_and_vertical_output_are_independent_of_example(self):
        recipe = {"format": "portrait", "audio": "voice.wav", "shots": [
            {"prompt": "A leaf turns.", "first": "start.png", "last": "end.jpg"},
            {"prompt": "Wind blows.", "reference_video": "motion.mp4"}]}
        assets = render_service.validate({"kind": "sequence", "job": recipe})
        self.assertEqual(assets, {"voice.wav": "audio", "start.png": "image",
                                  "end.jpg": "image", "motion.mp4": "video"})
        inputs = {name: self.root/name for name in assets}
        with patch.dict(os.environ, {"NETFLIX_LTX_DIR": str(self.root)}):
            cfg = sequence.request(recipe, recipe["shots"][1], inputs)
        self.assertEqual((cfg["width"], cfg["height"]), (448, 768))
        self.assertEqual(Path(cfg["reference_video"]), inputs["motion.mp4"])
        self.assertNotIn("warehouse", cfg["prompt"])
        recipe["shots"][0]["first"] = "../outside.png"
        with self.assertRaises(ValueError):
            render_service.validate({"kind": "sequence", "job": recipe})

    def test_boundary_inspection_uses_last_and_first_only(self):
        frame = 160*90
        with patch.object(sequence.media, "run", side_effect=[
                bytes(frame)+bytes([255])*frame, bytes([255])*frame+bytes(frame)]):
            self.assertEqual(sequence.seam("left", "right")["mean_luma_delta"], 0)
        with patch.object(sequence.media, "run", side_effect=[bytes(frame), bytes([255])*frame]):
            self.assertEqual(sequence.seam("left", "right")["changed_fraction"], 1)


if __name__ == "__main__":
    unittest.main()
