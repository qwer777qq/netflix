"""Optional isolated MediaPipe worker. Store geometry locally, never send frames."""

import argparse
from pathlib import Path

import cv2
import numpy as np

from .workflow import media, pipeline


def measure(path):
    import mediapipe as mp

    clip = cv2.VideoCapture(str(path))
    rows = []
    try:
        with mp.solutions.face_mesh.FaceMesh(
            static_image_mode=True,
            max_num_faces=2,
            refine_landmarks=True,
            min_detection_confidence=0.60,
        ) as detector:
            while True:
                ok, frame = clip.read()
                if not ok:
                    break
                h, w = frame.shape[:2]
                result = detector.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                if len(result.multi_face_landmarks or []) != 1:
                    raise ValueError(f"Need one clear face at frame {len(rows)}")
                pts = np.array(
                    [
                        (p.x * w, p.y * h)
                        for p in result.multi_face_landmarks[0].landmark
                    ]
                )
                l, r = pts[[234, 454], 0]
                mid, bottom = pts[[5, 152], 1]
                top = 2 * mid - bottom
                cx, cy = (pts[61] + pts[291]) / 2
                span = float(np.linalg.norm(pts[61] - pts[291]))
                ratio = float(np.linalg.norm(pts[13] - pts[14]) / max(span, 1))
                box = [
                    float(l),
                    float(top),
                    float(r),
                    float(bottom + 0.035 * (bottom - top)),
                ]
                if not (
                    0 <= l < r < w
                    and 0 <= top < box[3] < h
                    and r - l > 90
                    and span > 20
                    and l < cx < r
                    and mid < cy < bottom
                ):
                    raise ValueError(
                        f"Face too small, offscreen or turned at {len(rows)}"
                    )
                if (
                    rows
                    and np.linalg.norm(np.array(rows[-1]["center"]) - [cx, cy])
                    > span * 0.4
                ):
                    raise ValueError(f"Check for a cut at frame {len(rows)}")
                rows.append(
                    {
                        "box": box,
                        "center": [float(cx), float(cy)],
                        "span": span,
                        "opening": ratio,
                    }
                )
    finally:
        clip.release()
    if not rows:
        raise ValueError("No video frames")
    return {"sha256": media.sha256(path), "frames": rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("clip", type=Path)
    p.add_argument("dest", type=Path)
    args = p.parse_args()
    if args.dest.exists():
        p.error("Choose an unused report name")
    pipeline.save(args.dest, measure(args.clip))
