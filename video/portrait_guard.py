"""Local geometry and sharpness constraints for a talking shot.

These are conservative production heuristics. They cannot establish identity.
Only the mouth is editable. No frame interpolation, skin synthesis or eye warp.
"""
import cv2
import numpy as np


OUTLINE = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291,
           375, 321, 405, 314, 17, 84, 181, 91, 146]


def geometry(frame, pts):
    def length(i, j):
        return float(np.linalg.norm(pts[j] - pts[i]))

    # Horizontal eye corners survive blinks. Do not normalize eyelid opening.
    anchors = pts[[33, 133, 362, 263, 168, 234, 454, 10, 152]]
    across = length(33, 263)
    if not np.isfinite(pts).all() or across < 32:
        raise ValueError("Eyes too small for reliable local alignment")
    left, right = pts[33], pts[263]
    dx, dy = (right - left) / across
    # Same sampling scale for the eye/hairline texture metric on each frame.
    rot = np.array([[dx, dy], [-dy, dx]]) * (96.0 / across)
    m = np.column_stack((rot, np.array([32, 60]) - rot @ left))
    roi = cv2.warpAffine(frame, m, (160, 86), flags=cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REFLECT_101)
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3, scale=.125)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3, scale=.125)
    detail = float(np.percentile(cv2.magnitude(gx, gy), 94))
    return {
        "anchors": anchors.tolist(), "outer_lips": pts[OUTLINE].tolist(),
        "nose_base": pts[2].tolist(), "corners": pts[[61, 291]].tolist(),
        "head_px": length(234, 454), "height_px": length(10, 152),
        "eye_span": across, "eye_width": [length(33, 133), length(362, 263)],
        "detail": detail,
    }


def profile(rows):
    if not rows:
        raise ValueError("No measurements")
    def values(field):
        x = np.asarray([r[field] for r in rows], dtype=float)
        if not np.isfinite(x).all() or np.any(x < 0):
            raise ValueError("Invalid track")
        return x

    head = values("head_px")
    span = values("eye_span")
    shape = np.column_stack((span, values("height_px"), values("eye_width"))) / head[:, None]
    def jumps(arr, threshold):
        change = np.abs(np.diff(arr, axis=0)) / np.maximum(arr[:-1], .01)
        if change.ndim == 2:
            change = change.max(axis=1)
        return (np.flatnonzero(change > threshold) + 1).tolist()

    detail = values("detail")
    # A one-frame outlier can be defocus, a blink or a missed landmark.
    # Only sustained blur blocks a shot; report single geometry jumps separately.
    soft = detail < max(3., float(np.median(detail)) * .42)
    edges = np.flatnonzero(np.diff(np.r_[0, soft, 0])).reshape(-1, 2)
    return dict(head_median_px=float(np.median(head)), head_jump=jumps(head, .09),
                proportion_jump=jumps(shape, .19),
                detail_median=float(np.median(detail)),
                soft_runs=[[int(a), int(b)] for a, b in edges if b-a >= 5])


def compare(source, result):
    if not source or len(source) != len(result):
        raise ValueError("Need matching source and result frames")
    failures = []
    for i, (a, b) in enumerate(zip(source, result)):
        diff = np.linalg.norm(np.subtract(a["anchors"], b["anchors"]), axis=1)
        if (np.max(diff) > max(2.5, a["eye_span"] * .05)
                or abs(a["head_px"] - b["head_px"]) > .045 * a["head_px"]
                or np.any(np.abs(np.subtract(a["eye_width"], b["eye_width"]))
                          > np.maximum(2, np.array(a["eye_width"]) * .12))):
            failures.append(i)
    baseline, output = profile(source), profile(result)
    sharpness = output["detail_median"] / max(baseline["detail_median"], .01)
    passed = not (failures or output["soft_runs"] or output["head_jump"]
                  or output["proportion_jump"] or sharpness < .85)
    return dict(passed=passed, changed_frames=failures, detail_ratio=sharpness,
                source=baseline, output=output, human_review="pending")


def reference_check(reference, rows):
    """For a synthetic portrait: measure shape relative to the supplied still."""
    def proportions(r):
        return np.array([r["eye_span"], r["height_px"], *r["eye_width"]]) / r["head_px"]

    target = proportions(reference)
    if min(target) <= 0:
        raise ValueError("Reference geometry is incomplete")
    shape = np.array([proportions(r) for r in rows])
    error = np.abs(shape / target - 1)
    jumps = profile(rows)
    # Room for real head turns. Do not treat a blink as a change in eye size.
    geometry_errors = np.flatnonzero((error > [.13, .17, .27, .27]).any(axis=1))
    scale_errors = np.flatnonzero(np.abs(
        np.array([r["head_px"] for r in rows]) / jumps["head_median_px"] - 1
    ) > .14)
    texture = jumps["detail_median"] / max(reference["detail"], .01)
    ok = (not geometry_errors.size and not scale_errors.size and texture >= .68
          and not any(jumps[k] for k in ("soft_runs", "head_jump", "proportion_jump")))
    return dict(passed=bool(ok), shape_outliers=geometry_errors.tolist(),
                scale_outliers=scale_errors.tolist(), detail_ratio=texture,
                human_review="pending")


def lip_mask(row, box):
    """Soft contour of the actual outer lips. Zero above nose or near jaw."""
    x, y, u, v = box
    w = float(row["span"])
    cx, cy = row["center"]
    yy, xx = np.ogrid[y:v, x:u]
    if "outer_lips" not in row:  # legacy measurements
        radius = np.hypot((xx-cx)/(.70*w), (yy-cy)/(.42*w))
        return np.clip((1-radius)/.28, 0, 1).astype(np.float32)
    contour = np.asarray(row["outer_lips"]) - [x, y]
    gate = np.zeros((v-y, u-x), np.uint8)
    cv2.fillConvexPoly(gate, cv2.convexHull(np.rint(contour).astype(np.int32)), 1)
    # Reserve articulation space below the lips even when the donor is silent.
    r = max(1, round(.065*w))
    pad = max(1, round(.12*w))
    gate = cv2.dilate(gate, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*r+1, 2*pad+1)))
    available = cv2.distanceTransform(1-gate, cv2.DIST_L2, 5)
    allowed = np.minimum.reduce([
        (yy + np.zeros_like(xx)) - row["nose_base"][1] - .015*w,
        row["anchors"][-1][1] - .12*w - (yy + np.zeros_like(xx)),
        .72*w - np.abs(xx-cx) + np.zeros_like(yy),
        .49*w - np.abs(yy-cy-.04*w) + np.zeros_like(xx),
    ])
    edge = max(2., .105*w)
    t = np.clip(np.minimum(1-available/edge, allowed/edge), 0, 1)
    return (t*t*(3-2*t)).astype(np.float32)
