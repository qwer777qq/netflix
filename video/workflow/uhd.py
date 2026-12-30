"""Direct UHD compositing. Keep text, screens and facial texture on separate paths."""
from . import cinema

SIZES = {"lecture": (3840, 2160), "shortform": (2160, 3840)}
UNKNOWN = (None, "unknown", "unspecified")


def enabled(output):
    return (output["width"], output["height"]) in SIZES.values()


def record_source(report, source, size, role, crop=None, *, convert_matrix=False):
    tag = cinema.color_probe(source)
    for key in ("color_transfer", "color_primaries", "color_space"):
        if convert_matrix and key == "color_space" and tag[key] in ("smpte170m", "bt470bg"):
            continue
        if tag[key] not in (*UNKNOWN, "bt709", "gbr"):
            raise ValueError(f"Convert {role} to Rec.709 SDR before mixing: {key}={tag[key]}")
    sw, sh = crop[2:] if crop else (tag["width"], tag["height"])
    factor = min(size[0]/sw, size[1]/sh)
    report.setdefault("layers", []).append({
        "role":role, "source":tag, "effective_pixels":[sw,sh],
        "slot":list(size), "scale":round(factor,4), "enlarged":factor > 1.001,
        "untagged_assumed_sdr":any(tag[k] in UNKNOWN for k in
            ("color_transfer","color_primaries","color_space")),
    })


def presenter_box(segments, box):
    """Keep framing consistent across edits, including a low-resolution OBS inset."""
    x, y, w, h = box
    limit = 1.0
    for segment in segments:
        if segment["presenter_video"]:
            info = cinema.color_probe(segment["presenter_video"])
            # Never enlarge a low-resolution webcam to fill a UHD slot.
            limit = min(limit, max(info["width"]/w, info["height"]/h))
    cw, ch = int(w * limit / 2) * 2, int(h * limit / 2) * 2
    if min(cw, ch) < 2:
        raise ValueError("Presenter resolution is too small")
    return x + w - cw, y + h - ch, cw, ch


def match_heads(segments, box, head_sizes):
    """One isotropic fit per take, not per-frame zoom. Never crop gestures."""
    x, y, w, h = box
    inputs = {}
    for item in segments:
        sid = item["section"]["id"]
        if sid not in head_sizes:
            continue
        sw = cinema.color_probe(item["presenter_video"])
        head = float(head_sizes[sid])
        if not 0 < head <= sw["width"]:
            raise ValueError("Invalid camera head measurement")
        scale = min(1., w/sw["width"], h/sw["height"])
        inputs[sid] = (head, scale, sw["width"], sw["height"])
    if not inputs:
        return {}
    target = min(head * limit for head, limit, _, _ in inputs.values())
    fitted = {}
    for sid, (head, limit, iw, ih) in inputs.items():
        scale = min(limit, target / head)
        cw, ch = int(iw * scale / 2)*2, int(ih * scale / 2)*2
        if min(cw, ch) < 2:
            raise ValueError("Presenter is too small")
        # Fixed bottom-right slot centre. Even coordinates avoid chroma shifts.
        fitted[sid] = [x+2*((w-cw)//4), y+2*((h-ch)//4), cw, ch]
    return fitted


def layer(w, h, is_uhd, presenter=False, *, sdr_conversion=""):
    # Composite only once at delivery size. Don't apply portrait grading to screenshots.
    quality = ":flags=lanczos+accurate_rnd:out_color_matrix=bt709:out_range=tv,format=yuv420p10le" if is_uhd else ""
    if not is_uhd and sdr_conversion:
        quality = ":" + sdr_conversion
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2"
          f"{quality},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1")
    if is_uhd:
        if presenter:
            # Gentle S curve in legal-range luma. No sharpening of eyelids, hair or fingers.
            vf += ",lutyuv=y='clip(val+9*sin((val-502)*PI/438),64,940)'"
    return vf


def overlay(x, y, is_uhd):
    return f"overlay={x}:{y}:shortest=1" + (":format=yuv420p10" if is_uhd else "")


def backdrop(is_uhd):
    if not is_uhd:
        return ""
    return "[0:v]scale=out_color_matrix=bt709:out_range=tv,format=yuv420p10le[paper];"


def encoder(is_uhd):
    if not is_uhd:
        return ["-c:v","libx264","-crf","18","-preset","veryfast","-pix_fmt","yuv420p"]
    return ["-c:v","libx265","-preset","medium","-crf","15","-pix_fmt","yuv420p10le",
            "-x265-params","pools=4:frame-threads=2:log-level=error:colorprim=bt709:"
            "transfer=bt709:colormatrix=bt709:range=limited:aq-mode=3:repeat-headers=1",
            "-tag:v","hvc1","-color_primaries","bt709","-color_trc","bt709",
            "-colorspace","bt709","-color_range","tv"]


def finish(report, target, output, qa):
    if not enabled(output):
        return
    actual = cinema.color_probe(target)
    report["uhd"] = {"stream":actual, "hdr":False, "native_4k_capture_verified":False,
                     "graphics_at_delivery_size":True, "human_review":"pending"}
    valid = (actual["width"] == output["width"] and actual["height"] == output["height"] and
             actual["pix_fmt"] == "yuv420p10le" and
             actual["color_range"] == "tv" and
             all(actual[k] == "bt709" for k in ("color_transfer","color_space","color_primaries")))
    qa["checks"]["rec709_main10"] = valid
    qa["passed"] = qa["passed"] and valid
