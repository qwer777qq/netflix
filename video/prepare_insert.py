"""Prepare two portable jobs with a shared frame map, without uploading any media."""
import argparse
from pathlib import Path
import shutil

from .render_service import validate
from .workflow import media, performance, pipeline


def frame_map(start, fps, count, windows):
    if type(start) is not int or start < 0 or not 24 <= fps <= 60:
        raise ValueError("Select a start frame on a 24..60 fps camera take")
    # Use nominal frame numbers for NTSC sources. Preserve the true rate on export.
    nominal = round(fps) if abs(round(fps)*1000/1001-fps) < .001 else fps
    ids = [start + int(i*nominal/24) for i in range(9)]
    if ids[-1] >= count or any(ids[0]/fps < b and (ids[-1]+1)/fps > a for a,b in windows):
        raise ValueError("Choose a complete insert outside all marked speaking windows")
    return ids


def prepare(path, out, start, prompt, seed, restore):
    job = pipeline.read(path)
    validate({"kind":"performance","job":job})
    if "motion_insert" in job or job["take"].casefold() in ("insert.mp4","reference.mp4"):
        raise ValueError("Start from a base take using a distinct file name")
    take = pipeline.local_file(path.parent,job["take"])
    if take.parent != path.parent.resolve():
        raise ValueError("Keep the camera file in the same directory as the job")
    output, count, _ = performance.inspect_take(take,job)
    ids = frame_map(start,output["fps"],count,job["visible_speech"])
    scene = dict(format="landscape" if output["width"]==3840 else "portrait",
                 quality="native_4k",shots=[dict(prompt=prompt,seed=seed,frames=9,
                 reference_video="reference.mp4",restore_reference_frames=restore)])
    validate({"kind":"sequence","job":scene})
    job["motion_insert"] = dict(file="insert.mp4",camera_frames=ids)
    validate({"kind":"performance","job":job})
    out.mkdir(parents=True,exist_ok=False)
    expr = "+".join(f"eq(n,{n})" for n in ids)
    media.run(["ffmpeg","-v","error","-xerror","-n","-i",take,"-an",
               "-vf",f"trim=end_frame={ids[-1]+1},select='{expr}',settb=1/24,setpts=N",
               "-r",24,"-frames:v",9,"-c:v","libx264","-qp",0,"-pix_fmt","yuv420p",
               "-preset","ultrafast","-threads",6,"-map_metadata","-1",out/"reference.mp4"])
    shutil.copyfile(take,out/job["take"])
    if media.sha256(take) != media.sha256(out/job["take"]):
        raise ValueError("Camera file changed during preparation")
    pipeline.save(out/"scene.json",scene)
    pipeline.save(out/"performance.json",job)
    return ids


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("take",type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--start-frame",type=int,required=True)
    p.add_argument("--prompt",required=True)
    p.add_argument("--seed",type=int,default=0)
    p.add_argument("--restore-reference-frames",action="store_true")
    a = p.parse_args()
    print("Camera frames:",prepare(a.take,a.out,a.start_frame,a.prompt,a.seed,a.restore_reference_frames))
