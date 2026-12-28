import hashlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from video import download_musetalk, follow, lip_audit, lip_auto, lipsync
from video.workflow import media, pipeline


class Mouth(unittest.TestCase):
    def test_independent_alignment_and_guardrails(self):
        visual = np.random.default_rng(222).normal(size=(88, 7))
        audio = np.roll(visual, 1, axis=0)
        baseline = lip_audit.compare(visual, audio)
        self.assertEqual(baseline["ms"], 40)
        report = {
            "decode": True,
            "protected_master_match": True,
            "after": {"motion_warning": False, "quiet_gap": 0.02},
            "before": {"quiet_gap": 0.08},
        }
        candidate = {
            "path": "test",
            "report": report,
            "sync": lip_audit.compare(audio, audio),
        }
        self.assertEqual(lip_auto.select(baseline, [candidate]), "test")
        self.assertIsNone(lip_auto.select(candidate["sync"], [candidate]))
        report["protected_master_match"] = False
        self.assertIsNone(lip_auto.select(baseline, [candidate]))
        with self.assertRaises(ValueError):
            lip_audit.compare(visual[:12], audio)

    def test_correction_direction_and_pause(self):
        self.assertEqual(list(lipsync.retime([2, 3, 4], -1)), [2, 2, 3])
        wav = np.ones(20 * 640)
        wav[640 : 640 * 4] = 0
        wav[640 * 8 : 640 * 16] = 0
        weights = lipsync.pause_weights(wav, 20)
        self.assertEqual(weights[2], 0)
        self.assertEqual(weights[11], 1)
        with self.assertRaises(ValueError):
            lipsync.neutral_indices([{"opening": 0.19}])
        with self.assertRaises(ValueError):
            lipsync.run(None, None, None, None, True, audio_file="new", engine="timing")

    def test_audio_context_and_offset(self):
        windows = lipsync.audio_windows(750)
        self.assertEqual(windows.shape, (750, 10))
        self.assertEqual(windows[0].tolist(), list(range(-4, 6)))
        self.assertEqual(windows[-1, 4], 1498)
        self.assertEqual(lipsync.audio_windows(2, 1)[0, 4], 2)

    def test_consent_and_boundary(self):
        with self.assertRaises(ValueError):
            lipsync.run(None, None, None, None)
        with self.assertRaises(ValueError):
            lipsync.run(None, None, None, None, True, shift=12)

    def test_skin_only_and_digest(self):
        src = np.zeros((108, 108, 3), np.uint8)
        center = {"center": [55, 70], "span": 22}
        mouth = np.full((256, 256, 3), 140, np.uint8)
        res = lipsync.blend(src.copy(), mouth, center, [8, 5, 100, 102])
        self.assertTrue(res[70, 55].all())
        self.assertFalse(res[:55].any())

        def digest(image):
            h = hashlib.sha256()
            lipsync.digest(h, image, center)
            return h.hexdigest()

        self.assertEqual(digest(src), digest(res))
        res[3, 4] = 255
        self.assertNotEqual(digest(src), digest(res))

    def test_silent_track_and_frozen_face(self):
        audio = np.zeros(6400)
        frames = [{"opening": 0.12}] * 10
        with self.assertRaises(ValueError):
            lipsync.score(frames, audio)
        audio[3200:] = 0.2
        result = lipsync.score(frames, audio)
        self.assertTrue(result["motion_warning"])
        self.assertEqual(result["quiet_frames"], 3)

    def test_weights_offline(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(len(list(download_musetalk.files(d))), 7)
            with self.assertRaises(ValueError):
                download_musetalk.check(d)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class Tracking(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.source = self.base / "source.mp4"
        rng = np.random.default_rng(780)
        block = rng.integers(20, 245, (52, 52, 3), dtype=np.uint8)
        back = rng.integers(0, 200, (160, 256, 3), dtype=np.uint8)
        for i in range(25):
            f = back.copy()
            f[56:108, 80 + 2 * i : 132 + 2 * i] = block
            (self.base / f"{i:02d}.png").write_bytes(
                cv2.imencode(".png", f)[1].tobytes()
            )
        media.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-framerate",
                "24",
                "-i",
                self.base / "%02d.png",
                "-c:v",
                "libx264",
                "-crf",
                "14",
                "-pix_fmt",
                "yuv420p",
                self.source,
            ]
        )

    def test_follow_and_detect_subject_loss(self):
        folder = self.base / "g"
        track = follow.guide(self.source, [85, 61, 42, 42], folder)
        self.assertEqual(track["frames"], 25)
        self.assertLess(np.ptp(np.array(track["subject"])[:, 0]), 0.02)
        self.assertGreater(track["offsets"][-1][0] - track["offsets"][0][0], 40)
        self.assertFalse(follow.inspect_subject(folder, folder / "guide.mp4")["flags"])
        other = self.base / "blank.mp4"
        media.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=256x160:r=24",
                "-frames:v",
                "25",
                "-pix_fmt",
                "yuv420p",
                other,
            ]
        )
        bad = follow.inspect_subject(folder, other)
        self.assertIn("subject_mismatch", bad["flags"])
        self.assertEqual(len(bad["failed_frames"]), 25)

    def test_request_reaches_renderer(self):
        path = self.base / "input.json"
        pipeline.save(
            path,
            {
                "version": 1,
                "prompt": "Follow box",
                "fps": 24,
                "frames": 25,
                "width": 256,
                "height": 160,
            },
        )
        with patch.object(
            follow.local_video,
            "run",
            side_effect=lambda p, folder: p.parent / "guide.mp4",
        ):
            result = follow.render(
                path, self.base / "out", self.source, [85, 61, 42, 42]
            )
        self.assertEqual(result["review"], "human_review_required")
        self.assertEqual(
            pipeline.read(self.base / "out" / "job.json")["reference_video"],
            "guide.mp4",
        )

    def test_no_texture_or_wrong_region(self):
        with self.assertRaises(ValueError):
            follow.anchors(np.zeros((100, 100), np.uint8), [0, 0, 50, 50])
        with self.assertRaises(ValueError):
            follow.anchors(np.zeros((100, 100), np.uint8), [-1, 5, 50, 50])
