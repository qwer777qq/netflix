"""Match a native motion insert to its exact source. Never retouch a finger in isolation."""
from . import media


def _luma(path, landscape, start=0, indices=None):
    import numpy as np
    w, h = (3840, 2160) if landscape else (2160, 3840)
    # trim by presentation frame rather than using a keyframe seek. Analysis only.
    selection = f"trim=start_frame={start}:end_frame={start+9}"
    if indices:
        selection = f"trim=end_frame={indices[-1]+1},select='" + "+".join(f"eq(n,{i})" for i in indices) + "'"
    vf = (f"{selection},crop={w}:{h},"
          f"scale={w//4}:{h//4}:flags=area,format=gray")
    raw = media.run(["ffmpeg", "-v", "error", "-xerror", "-i", path, "-an", "-vf", vf,
                     "-fps_mode", "passthrough", "-f", "rawvideo", "-"], binary=True)
    if len(raw) != 9*(w//4)*(h//4):
        raise ValueError("Missing frames in motion reference or output")
    return np.frombuffer(raw, np.uint8).reshape(9, h//4, w//4)


def compare(source, result):
    """Find local departures even if motion and global contrast are plausible."""
    import numpy as np
    if source.shape != result.shape or source.ndim != 3 or len(source) != 9:
        raise ValueError("Motion comparison requires nine paired frames")
    delta = np.abs(result.astype(np.float32)-source.astype(np.float32))
    # Pin the grid to both edges, retaining the last partial tile.
    pad_y, pad_x = (-delta.shape[1]) % 32, (-delta.shape[2]) % 32
    pixels = np.pad(delta, ((0,0),(0,pad_y),(0,pad_x)), mode="reflect")
    n, h, w = pixels.shape
    blocks = pixels.reshape(n,h//32,32,w//32,32).mean(axis=(2,4))
    extreme = blocks.max(axis=(1,2))
    broad = np.percentile(blocks,99,axis=(1,2))
    bad = np.flatnonzero((extreme > 24) | (broad > 15)).tolist()
    return dict(passed=not bad, suspect_frames=bad, tile_px_at_source=128,
                worst_tile_mae=extreme.astype(float).round(2).tolist(), p99_tile_mae=broad.round(2).tolist())


def assess(reference, result, landscape, start=0):
    return compare(_luma(reference,landscape), _luma(result,landscape,start))


def inspect_insert(src, clip, indices, output, count, windows):
    """Check the original clock, no coverage of the marked speaking performance."""
    info = media.probe(clip)
    rate = output["fps"]
    if ((info["width"],info["height"]) != (output["width"],output["height"])
            or abs(info["fps"]-24) > .001 or abs(info["duration"]-.375) > .003 or info["audio"]):
        raise ValueError("Use a silent nine-frame native insert at 24 fps with identical dimensions")
    if indices[-1] >= count or any(abs((n-indices[0])/rate-i/24) > 1/rate for i,n in enumerate(indices)):
        raise ValueError("Frame map must track the source clock")
    if any(indices[0]/rate < end and (indices[-1]+1)/rate > start for start,end in windows):
        raise ValueError("Keep the entire speaking window on camera")
    landscape = output["width"] == 3840
    report = compare(_luma(src,landscape,indices=indices), _luma(clip,landscape))
    if not report["passed"]:
        raise ValueError("Insert does not follow the source performance")
    return dict(sha256=media.sha256(clip), camera_frames=indices, reference_check=report)


def restore(reference, generated, dest, frames, grid):
    """Explicit opt-in, at most two complete source frames, audio never touched."""
    if not 1 <= len(frames) <= 2 or any(type(i) is not int or not 0 <= i <= 8 for i in frames):
        raise ValueError("Excessive motion divergence. Rework the shot")
    w, h = grid
    when = "+".join(f"eq(n,{i})" for i in frames)
    graph = (f"[0:v]settb=1/24,setpts=N,setsar=1[a];"
             f"[1:v]trim=end_frame=9,settb=1/24,setpts=N,setsar=1,"
             f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2[b];"
             f"[a][b]overlay=enable='{when}':shortest=1:format=yuv420[v]")
    media.run(["ffmpeg", "-v", "error", "-xerror", "-n", "-i", generated, "-i", reference,
               "-filter_complex", graph, "-map", "[v]", "-an", "-c:v", "libx264", "-crf", 13,
               "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", dest])
