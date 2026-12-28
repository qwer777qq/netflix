import unittest
from unittest.mock import patch

import numpy as np

from video import portrait_guard as guard
from video.workflow import uhd


def sample(**changes):
    row = dict(anchors=[[30, 20], [43, 20], [57, 20], [70, 20], [50, 22],
                        [20, 46], [80, 46], [50, 6], [50, 92]],
               outer_lips=[[35, 59], [50, 55], [65, 59], [50, 65]],
               center=[50, 60], span=30, nose_base=[50, 48], head_px=60.,
               height_px=86., eye_span=40., eye_width=[13., 13.], detail=14.)
    return dict(row, **changes)


class FaceSafety(unittest.TestCase):
    def test_only_lip_region_is_editable(self):
        mask = guard.lip_mask(sample(), (0, 0, 100, 100))
        self.assertEqual(mask[60, 50], 1)
        self.assertFalse(mask[:49].any())
        self.assertFalse(mask[:, :25].any())
        self.assertFalse(mask[80:].any())

    def test_eye_shape_and_focus(self):
        src = [sample()] * 10
        self.assertTrue(guard.compare(src, src)["passed"])
        self.assertFalse(guard.compare(src, [sample(detail=7.)] * 10)["passed"])
        self.assertFalse(guard.reference_check(sample(), [sample(eye_width=[7, 13])]*10)["passed"])
        self.assertFalse(guard.compare(src, src[:9]+[sample(head_px=75.)])["passed"])

    @patch("video.workflow.uhd.cinema.color_probe", return_value={"width":480, "height":270})
    def test_cut_scale_and_no_upsampling(self, _probe):
        clips = [{"section":{"id":i}, "presenter_video":i} for i in ("a", "b")]
        slots = uhd.match_heads(clips, (2800, 1300, 896, 640), {"a":100, "b":125})
        self.assertEqual(slots["a"][2:], [480, 270])
        self.assertEqual(slots["b"][2:], [384, 216])
        self.assertTrue(all(n % 2 == 0 for slot in slots.values() for n in slot))
