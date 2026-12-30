"""SDR browser delivery regression tests. No private footage or GPU required."""
import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from video.workflow import lecture, lecture_sdr, media, pipeline, uhd
from video.workflow.__main__ import main


class LectureDeliveryContract(unittest.TestCase):
    def test_each_output_field_matters_even_with_matching_pixel_format(self):
        good = dict(lecture_sdr.EXPECTED, profile="High")
        for field, wrong in (("codec_name", "hevc"), ("pix_fmt", "yuv444p"),
                             ("profile", "High 4:4:4 Predictive"), ("color_space", "gbr"),
                             ("color_range", "pc"), ("color_transfer", "smpte2084"),
                             ("color_primaries", "bt2020"), ("color_space", "smpte170m")):
            for value in (wrong, None):
                with self.subTest(field=field, value=value), patch.object(
                        lecture_sdr, "stream", return_value={**good, field: value}):
                    check = lecture_sdr.check("sample.mp4")
                    self.assertFalse(check["passed"])
                    self.assertEqual(check["failed_fields"], [field])
        qa = {"passed": False, "checks": {"duration": False}}
        with patch.object(lecture_sdr, "stream", return_value=good):
            lecture_sdr.finish({}, "sample.mp4", qa)
        self.assertTrue(qa["checks"]["rec709_h264_420"])
        self.assertFalse(qa["passed"])

    def test_never_retag_pq_hlg_or_wide_gamut_as_sdr(self):
        for field, value in (("color_transfer", "smpte2084"), ("color_transfer", "arib-std-b67"),
                             ("color_primaries", "bt2020"), ("color_space", "bt2020nc")):
            with self.subTest(value=value), patch.object(
                    lecture_sdr, "stream", return_value={**lecture_sdr.EXPECTED, field: value}):
                with self.assertRaisesRegex(ValueError, "HDR"):
                    lecture_sdr.check_source("source.mp4")

    def test_uhd_still_uses_main10_and_other_modes_do_not_inherit_the_lecture_filter(self):
        self.assertIn("libx265", uhd.encoder(True))
        self.assertIn("yuv420p10le", uhd.encoder(True))
        self.assertNotIn("out_color_matrix", uhd.layer(320, 180, False))
        self.assertIn("format=yuv420p10le", uhd.layer(320, 180, True))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class LectureDeliveryMedia(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_legacy_rgb_and_untagged_yuv_are_rejected(self):
        for codec, fmt in (("libx264rgb", "rgb24"), ("libx264", "yuv444p"), ("libx264", "yuv420p")):
            with self.subTest(fmt=fmt):
                folder = self.root / fmt
                folder.mkdir()
                video = folder / "final.mp4"
                media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=0.3",
                           "-c:v", codec, "-pix_fmt", fmt, video])
                output = io.StringIO()
                with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as stop:
                    main(["lecture-color-check", str(video)])
                self.assertEqual(stop.exception.code, 1)
                result = json.loads(output.getvalue())
                self.assertFalse(result["passed"])
                if fmt == "rgb24":
                    self.assertEqual(result["stream"]["pix_fmt"], "gbrp")
                    self.assertIn("profile", result["failed_fields"])
                if fmt == "yuv420p":
                    self.assertNotIn("pix_fmt", result["failed_fields"])
                    self.assertIn("color_primaries", result["failed_fields"])
                manifest = folder / "manifest.json"
                pipeline.save(manifest, {"kind": "lecture", "job": lecture.template(),
                                         "sha256": media.sha256(video), "status": "awaiting_review",
                                         "qa": {"passed": True, "checks": {}, "media": {"audio": False}}})
                with self.assertRaisesRegex(ValueError, "Lecture color check failed"):
                    pipeline.review(folder, "fixture", "pass", "not_applicable", "test")
                self.assertEqual(pipeline.read(manifest)["status"], "qa_failed")
                self.assertFalse(pipeline.read(manifest)["qa"]["passed"])

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow required")
    def test_rgb_encoder_regression_blocks_the_completed_render(self):
        source = self.root / "screen.mp4"
        media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=180x320:r=10:d=0.6",
                   "-c:v", "libx264rgb", source])
        job = lecture.template()
        job["output"].update(width=640, height=360, fps=10)
        job["sections"][0]["screen"]["file"] = source.name
        job["sections"][0]["audio"]["mode"] = "none"
        pipeline.save(self.root / "job.json", job)
        # Exercise a real RGB bitstream even on runners without an NVENC device.
        with patch.object(uhd, "encoder", return_value=["-c:v", "libx264rgb", "-pix_fmt", "rgb24"]), \
                patch.object(lecture_sdr, "ENCODER_TAGS", []), self.assertRaisesRegex(ValueError, "Technical QA"):
            lecture.render(self.root / "job.json", self.root / "out")
        report = pipeline.read(self.root / "out" / "manifest.json")
        self.assertEqual(report["status"], "qa_failed")
        self.assertTrue(report["qa"]["checks"]["full_decode"])
        self.assertFalse(report["qa"]["checks"]["rec709_h264_420"])
        self.assertEqual(report["lecture_sdr"]["stream"]["pix_fmt"], "gbrp")

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow required")
    def test_uhd_lecture_uses_main10_without_the_sdr8_gate(self):
        source = self.root / "screen.mp4"
        media.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=10:d=0.4",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", source])
        job = lecture.template()
        job["output"].update(width=3840, height=2160, fps=10)
        job["sections"][0]["screen"]["file"] = source.name
        job["sections"][0]["audio"]["mode"] = "none"
        pipeline.save(self.root / "job.json", job)
        final = lecture.render(self.root / "job.json", self.root / "out")
        report = pipeline.read(final.parent / "manifest.json")
        self.assertTrue(report["qa"]["checks"]["rec709_main10"])
        self.assertNotIn("lecture_sdr", report)
        self.assertEqual(lecture_sdr.stream(final)["profile"], "Main 10")

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow required")
    def test_rgb_screen_presenter_and_background_are_converted_not_just_tagged(self):
        # Saturated red has Y=63 limited BT.709 but Y=81 limited BT.601.
        stripes = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (128, 128, 128)]
        source = self.root / "bars.ppm"
        source.write_bytes(b"P6\n160 300\n255\n" + b"".join(bytes(rgb)*160*60 for rgb in stripes))
        video = self.root / "rgb.mp4"
        media.run(["ffmpeg", "-v", "error", "-loop", "1", "-framerate", "10", "-i", source,
                   "-t", "0.6", "-c:v", "libx264rgb", "-crf", "0", "-pix_fmt", "rgb24", video])
        self.assertEqual(lecture_sdr.stream(video)["pix_fmt"], "gbrp")
        job = lecture.template()
        job["output"].update(width=640, height=360, fps=10)
        job["layout"]["background"] = "#ff0000"
        section = job["sections"][0]
        section["screen"]["file"] = video.name
        section["presenter_video"] = {"file": video.name, "start": 0}
        section["audio"]["mode"] = "none"
        pipeline.save(self.root / "job.json", job)
        final = lecture.render(self.root / "job.json", self.root / "out")
        report = pipeline.read(final.parent / "manifest.json")
        self.assertTrue(report["qa"]["checks"]["rec709_h264_420"])
        self.assertEqual(report["status"], "awaiting_review")
        self.assertTrue(lecture_sdr.check(final.parent / "work" / "001.mov")["passed"])
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            main(["lecture-color-check", str(final)])
        self.assertTrue(json.loads(result.getvalue())["passed"])
        frame = media.run(["ffmpeg", "-v", "error", "-i", final, "-frames:v", "1",
                           "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"], binary=True)

        def sample(x, y):
            uv = y//2*320 + x//2
            return (frame[y*640+x], frame[640*360+uv], frame[640*360+320*180+uv])

        expected = [(63, 102, 240), (173, 42, 26), (32, 240, 118), (235, 128, 128), (126, 128, 128)]
        for x, top, height in ((320, 32, 300), (555, 226, 106)):
            for i, triplet in enumerate(expected):
                y = top + int((i+.5)*height/5)
                for actual, want in zip(sample(x, y), triplet):
                    self.assertAlmostEqual(actual, want, delta=4, msg=f"sample {x},{y}: {sample(x,y)}")
        self.assertAlmostEqual(sample(60, 200)[0], 63, delta=3)
