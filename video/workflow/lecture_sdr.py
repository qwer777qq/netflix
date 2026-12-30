"""Browser-compatible 8-bit lecture delivery. UHD and HDR use their own contracts."""
import json
from pathlib import Path

from . import media

# Matrix conversion must happen before overlay negotiates a default pixel format.
# Merely attaching BT.709 metadata to pixels converted with BT.601 changes hues.
CONVERSION = ("out_color_matrix=bt709:out_range=tv,format=yuv420p,"
              "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709")
BACKDROP = f"[0:v]scale={CONVERSION}[paper];"
ENCODER_TAGS = ["-profile:v", "high", "-color_primaries", "bt709",
                "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
EXPECTED = {"codec_name": "h264", "pix_fmt": "yuv420p", "color_range": "tv",
            "color_space": "bt709", "color_transfer": "bt709", "color_primaries": "bt709"}
PROFILES = ("Constrained Baseline", "Baseline", "Main", "High")


def stream(path):
    fields = (*EXPECTED, "profile")
    data = media.run(["ffprobe", "-v", "error", "-select_streams", "V",
                      "-show_entries", "stream="+",".join(fields), "-of", "json",
                      Path(path).resolve()])
    streams = json.loads(data)["streams"]
    if len(streams) != 1:
        raise ValueError("Expected one lecture video stream")
    return {key: streams[0].get(key) for key in fields}


def check_source(path):
    # RGB/4:4:4 is fine for compositing. Never relabel HDR as SDR.
    info = stream(path)
    if (info["color_transfer"] in ("smpte2084", "arib-std-b67") or
            info["color_primaries"] == "bt2020" or info["color_space"] in ("bt2020nc", "bt2020c")):
        raise ValueError("Convert HDR/wide-gamut media to BT.709 SDR before lecture assembly")


def check(path):
    actual = stream(path)
    failed = [key for key, value in EXPECTED.items() if actual[key] != value]
    if actual["profile"] not in PROFILES:
        failed.append("profile")
    return {"passed": not failed, "stream": actual, "failed_fields": failed}


def finish(report, target, qa):
    result = check(target)
    report["lecture_sdr"] = result
    qa["checks"]["rec709_h264_420"] = result["passed"]
    qa["passed"] = qa["passed"] and result["passed"]
