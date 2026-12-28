"""Optional isolated MediaPipe worker. Store geometry locally, never send frames."""

import argparse
import contextlib
from pathlib import Path

import cv2
import numpy as np

from .workflow import media, pipeline
from .portrait_guard import geometry, profile, reference_check


def performance(pts, palms, w, h, center, span):
    """Report gestures without pasting or synthesizing any hands or eyelids."""
    def length(a, b):
        return float(np.linalg.norm(pts[a] - pts[b]))

    across = pts[263] - pts[33]
    # Use an expanded ellipse so a fingertip near the feather also blocks a dub.
    scale = np.array([span * 1.10, span * .76])
    blocked = False
    for palm in palms:
        pixels = np.array([(p.x * w, p.y * h) for p in palm.landmark])
        hull = cv2.convexHull(((pixels - center) / scale).astype(np.float32))
        if cv2.pointPolygonTest(hull, (0., 0.), True) >= -1:
            blocked = True
    return dict(
        hands=len(palms), mouth_covered=blocked,
        eyes=.5 * (length(159, 145) / max(length(33, 133), 1)
                   + length(386, 374) / max(length(362, 263), 1)),
        roll=float(np.degrees(np.arctan2(across[1], across[0]))),
    )


def measure(path, with_performance=False):
    import mediapipe as mp

    clip = cv2.VideoCapture(str(path))
    rows = []
    try:
        with contextlib.ExitStack() as stack:
            hands = None
            if with_performance:
                hands = stack.enter_context(mp.solutions.hands.Hands(
                    max_num_hands=2, min_detection_confidence=.45,
                    min_tracking_confidence=.5,
                ))
            detector = stack.enter_context(mp.solutions.face_mesh.FaceMesh(
                static_image_mode=True,
                max_num_faces=2,
                refine_landmarks=True,
                min_detection_confidence=0.60,
            ))
            while True:
                ok, frame = clip.read()
                if not ok:
                    break
                h, w = frame.shape[:2]
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                result = detector.process(rgb)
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
                rows[-1].update(geometry(frame, pts))
                if hands is not None:
                    palms = hands.process(rgb).multi_hand_landmarks or []
                    rows[-1].update(performance(pts, palms, w, h, (cx, cy), span))
    finally:
        clip.release()
    if not rows:
        raise ValueError("No video frames")
    return {"sha256": media.sha256(path), "frames": rows, "portrait": profile(rows)}


def still(path):
    import mediapipe as mp

    frame = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("Cannot read the original portrait")
    h, w = frame.shape[:2]
    with mp.solutions.face_mesh.FaceMesh(
        static_image_mode=True, max_num_faces=2, refine_landmarks=True,
        min_detection_confidence=.60,
    ) as detector:
        faces = detector.process(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)).multi_face_landmarks
        if len(faces or []) != 1:
            raise ValueError("Choose a reference photo with one clear face")
        pts = np.array([(p.x*w, p.y*h) for p in faces[0].landmark])
    return geometry(frame, pts)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("clip", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("--performance", action="store_true")
    p.add_argument("--reference", type=Path, help="Authorized portrait for shape comparison")
    args = p.parse_args()
    if args.dest.exists():
        p.error("Choose an unused report name")
    report = measure(args.clip, args.performance)
    if args.reference:
        report["reference_sha256"] = media.sha256(args.reference)
        report["comparison"] = reference_check(still(args.reference), report["frames"])
    pipeline.save(args.dest, report)
