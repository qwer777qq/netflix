"""Frame-accurate sampling of screen captures which pause while the UI is idle."""
import math
from pathlib import Path


def screen_input(source, start_s, fps):
    """Return FFmpeg input args and a filter prefix for an indexed local capture.

    Do not seek to the next decoded image and reset its timestamp to zero.
    A sparse recording can hold the *previous* image for several seconds.
    Keep packets back to the seek point and sample the last displayed image
    at t=0 before applying crop, scale or any editorial annotations.
    """
    if not math.isfinite(start_s) or start_s < 0 or not isinstance(fps, int) or not 1 <= fps <= 120:
        raise ValueError("Expected a nonnegative start and integer fps from 1 to 120")
    path = Path(source).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Expected an indexed capture")
    # Negative preroll timestamps are intentional. FFmpeg's normal input seek
    # would discard the currently visible screen before the fps filter sees it.
    return (["-noaccurate_seek", "-ss", f"{start_s:.9f}", "-i", str(path)],
            f"fps={fps}:start_time=0:round=up")
