"""Inspect motion of authorized local media. A technical filter, never a quality certificate."""

import argparse
import json
import math
from pathlib import Path
import subprocess

import cv2
import numpy as np

from .workflow import media, pipeline


def movement(a, b):
    # Track the perimeter to estimate background motion. It may include foreground.
    mask = np.full_like(a, 255)
    h, w = a.shape
    mask[h // 5 : 4 * h // 5, w // 5 : 4 * w // 5] = 0
    points = cv2.goodFeaturesToTrack(a, 160, 0.008, 5, mask=mask)
    if points is None or len(points) < 8:
        return None
    after, ok, _ = cv2.calcOpticalFlowPyrLK(
        a, b, points, None, winSize=(15, 15), maxLevel=3
    )
    valid = ok.ravel().astype(bool)
    if valid.sum() < 8:
        return None
    matrix, inliers = cv2.estimateAffinePartial2D(
        points[valid], after[valid], method=cv2.RANSAC, ransacReprojThreshold=1.6
    )
    if matrix is None or inliers.sum() < 8 or inliers.mean() < 0.55:
        return None
    center = np.array([w * 0.5, h * 0.5])
    dx, dy = (matrix[:, :2] @ center + matrix[:, 2] - center) / math.hypot(w, h)
    zoom = math.hypot(*matrix[0, :2])
    if not 0.7 < zoom < 1.4:
        return None
    aligned = cv2.warpAffine(a, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE)
    delta = cv2.absdiff(aligned, b)
    return dict(
        dx=round(float(dx), 5),
        dy=round(float(dy), 5),
        zoom=round(zoom, 5),
        rotation_deg=round(math.degrees(math.atan2(matrix[1, 0], matrix[0, 0])), 3),
        inliers=int(inliers.sum()),
        center_changed=round(
            float((delta[h // 5 : 4 * h // 5, w // 5 : 4 * w // 5] > 12).mean()), 5
        ),
    )


def camera_stats(rows, rate):
    """Separate sustained scale change from back-and-forth motion within shots."""
    prev = None
    zoom = []
    reversals = pairs = 0
    for row in rows:
        bg = row["background"]
        if not bg:
            prev = None
            continue
        zoom.append(math.log(bg["zoom"]) * rate)
        v = (bg["dx"] * rate, bg["dy"] * rate)
        if prev is not None and min(math.hypot(*prev), math.hypot(*v)) > 0.01:
            pairs += 1
            if sum(a*b for a, b in zip(prev, v)) < -0.6 * math.hypot(*prev) * math.hypot(*v):
                reversals += 1
        prev = v
    return dict(
        median_log_scale_rate=round(float(np.median(zoom)), 5) if zoom else None,
        direction_reversals=reversals,
        moving_pairs=pairs,
    )


def inspect(file, rate=8):
    if type(rate) != int or not 1 <= rate <= 60:
        raise ValueError("Expected sample rate 1..60")
    file = Path(file).resolve(strict=True)
    info = media.probe(file)
    rate = min(rate, max(1, int(round(info["fps"]))))
    w, h = [
        max(32, round(288 * info[k] / max(info["width"], info["height"])))
        for k in ("width", "height")
    ]
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-xerror",
        "-i",
        str(file),
        "-map",
        "0:v:0",
        "-vf",
        f"fps={rate},scale={w}:{h}:flags=area,format=gray",
        "-f",
        "rawvideo",
        "-",
    ]
    previous = None
    rows = []
    still = longest = 0
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        try:
            while True:
                data = p.stdout.read(w * h)
                if not data:
                    break
                frame = np.frombuffer(data, dtype=np.uint8).reshape(h, w)
                if previous is not None:
                    delta = cv2.absdiff(previous, frame)
                    frac = float((delta > 12).mean())
                    mad = float(delta.mean())
                    cut = mad > 32 and frac > 0.49
                    still = still + 1 if mad < 0.7 and frac < 0.003 else 0
                    longest = max(longest, still)
                    rows.append(
                        dict(
                            t=round((len(rows) + 1) / rate, 4),
                            luma_change=round(mad, 3),
                            area_changed=round(frac, 5),
                            large_change=cut,
                            still=bool(still),
                            texture=round(
                                float(cv2.Laplacian(frame, cv2.CV_32F).var()), 2
                            ),
                            background=None if cut else movement(previous, frame),
                        )
                    )
                previous = frame
        finally:
            p.stdout.close()
        if p.wait():
            raise ValueError("Decode failed")
    if not rows:
        raise ValueError("Insufficient frames")
    tracked = [r["background"] for r in rows if r["background"] is not None]

    def avg(xs):
        return round(sum(xs) / len(xs), 5) if xs else None

    summary = dict(
        still_share=avg([r["still"] for r in rows]),
        longest_still_s=round(longest / rate, 3),
        changed_area=avg([r["area_changed"] for r in rows]),
        tracking_coverage=round(len(tracked) / len(rows), 4),
        displacement_per_second=avg(
            [math.hypot(t["dx"], t["dy"]) * rate for t in tracked]
        ),
        center_residual=avg([t["center_changed"] for t in tracked]),
        large_change_times=[r["t"] for r in rows if r["large_change"]],
        **camera_stats(rows, rate),
    )
    return dict(
        sha256=media.sha256(file),
        media=info,
        sample_hz=rate,
        summary=summary,
        samples=rows,
        human_review="pending",
    )


def compare(candidate, reference):
    if candidate["sample_hz"] != reference["sample_hz"]:
        raise ValueError("Select a common sample rate")
    keys = ("still_share", "changed_area", "displacement_per_second", "center_residual")
    diff = {}
    for key in keys:
        a, b = candidate["summary"][key], reference["summary"][key]
        if (
            key in ("displacement_per_second", "center_residual")
            and min(c["summary"]["tracking_coverage"] for c in (candidate, reference))
            < 0.5
        ):
            continue
        if a is not None and b is not None:
            diff[key] = round(a - b, 5)
    return diff


def review(report, mode="natural"):
    s = report["summary"]
    reasons = []
    if s["still_share"] > 0.85:
        reasons.append("mostly_static")
    if mode in ("action", "tracking") and s["longest_still_s"] >= 0.5:
        reasons.append("motion_stalled")
    if mode == "tracking" and (
        s["tracking_coverage"] < 0.5
        or ((s["displacement_per_second"] or 0) < 0.005
            and abs(s.get("median_log_scale_rate") or 0) < 0.02)
    ):
        reasons.append("camera_motion_unverified")
    if mode in ("tracking", "locked") and s.get("moving_pairs", 0) >= 4:
        if s["direction_reversals"] / s["moving_pairs"] >= 0.5:
            reasons.append("check_repeated_camera_reversals")
    if (
        mode == "locked"
        and s["tracking_coverage"] >= 0.5
        and (s["displacement_per_second"] > 0.03
             or abs(s.get("median_log_scale_rate") or 0) > 0.04)
    ):
        reasons.append("check_camera_drift")
    return reasons


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--reference", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rate", type=int, default=8)
    p.add_argument(
        "--mode", choices=("natural", "action", "tracking", "locked", "product", "dialogue", "portrait"), default="natural"
    )
    p.add_argument("--strict", action="store_true")
    args = p.parse_args()
    if args.out.exists():
        p.error("Use a new report path")
    result = inspect(args.file, args.rate)
    if args.reference:
        ref = inspect(args.reference, args.rate)
        result.update(
            reference={k: ref[k] for k in ("sha256", "summary", "media")},
            candidate_minus_reference=compare(result, ref),
        )
    result["flags"] = review(result, args.mode)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    pipeline.save(args.out, result)
    print(json.dumps({k: result[k] for k in ("summary", "flags", "human_review")}))
    if args.strict and result["flags"]:
        raise SystemExit(2)
