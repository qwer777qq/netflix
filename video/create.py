"""One local command from scene prompts to a rendered short or lecture."""
import argparse
from pathlib import Path

from .workflow import lecture, shortform, pipeline, studio, local_video


def plan(prompts, out, model_dir, *, kind="lecture", device="cuda", first=None, last=None,
         extend=None, connect=False, heading="여행 영상 만들기", hook=("눈 내리는 운하", "어떻게 담을까?"),
         brand="", seed=42, frames=49, steps=30, direction=None, size=512):
    if kind not in ("shortform", "lecture") or not 1 <= len(prompts) <= 200:
        raise ValueError("Select a format and supply 1..200 shots")
    if size not in (320,512,768,1024,1280):
        raise ValueError("Unsupported long edge")
    shared = pipeline.read(direction) if direction else {}
    if isinstance(shared,list) and len(shared)!=len(prompts):
        raise ValueError("Supply one direction per shot")
    recipe = studio.template(kind)
    if kind == "shortform":
        composition = shortform.template()
        composition.update(hook=list(hook), brand=brand)
    else:
        composition = lecture.template()
        composition["title"] = heading
        composition["layout"]["brand"] = brand
    composition["sections"] = []
    files = {}
    for i, text in enumerate(prompts):
        sid = f"shot-{i+1:03}"
        shot = local_video.template()
        shot.update(prompt=text, device=device, model_dir=str(Path(model_dir).resolve()),
                    frames=frames, steps=steps, seed=seed+i)
        if not i:
            for key, value in (("first", first), ("extend", extend)):
                if value:
                    shot[key] = str(Path(value).resolve(strict=True))
        if i == len(prompts)-1 and last:
            shot["last"] = str(Path(last).resolve(strict=True))
        shot["direction"] = shared[i] if isinstance(shared,list) else shared
        short = round(size*9/16/32)*32
        shot.update(width=short if kind=="lecture" else size, height=size if kind=="lecture" else short)
        files[sid+".json"] = local_video.validate(shot)
        section = lecture.template()["sections"][0]
        section.update(id=sid, title=f"Scene {i+1:02}", notes=[], narration="")
        section["audio"]["mode"] = "none"
        section["screen"]["file"] = f"scenes/{sid}/scene.mp4"
        composition["sections"].append(section)
        recipe["scenes"].append({"section": sid, "job": sid+".json",
                                 "continue_previous": i > 0 and connect})
    (lecture if kind == "lecture" else shortform).validate(composition)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        pipeline.save(out/name, data)
    pipeline.save(out/"composition.json", composition)
    pipeline.save(out/"studio.json", recipe)
    return out/"studio.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, default=Path("weights/ltx"))
    parser.add_argument("--format", choices=["shortform","lecture"], required=True)
    parser.add_argument("--device", choices=["cpu","cuda"], default="cuda")
    parser.add_argument("--first", type=Path)
    parser.add_argument("--last", type=Path)
    parser.add_argument("--extend", type=Path)
    parser.add_argument("--connect", action="store_true")
    parser.add_argument("--direction", type=Path, help="Shared JSON direction or ordered list per shot")
    parser.add_argument("--size", type=int, default=512)
    parser.add_argument("--heading", default="영상 제작 실습")
    parser.add_argument("--hook", nargs=2, default=["첫 장면부터","직접 만들어 봅니다"])
    parser.add_argument("--brand", default="")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--frames", type=int, default=49)
    parser.add_argument("--steps", type=int, default=30)
    parser.add_argument("--plan-only", action="store_true")
    args = vars(parser.parse_args())
    dry = args.pop("plan_only")
    recipe = plan(args.pop("prompt"), kind=args.pop("format"), **args)
    print(recipe if dry else studio.run(recipe, recipe.parent/"result"))


if __name__ == "__main__":
    main()
