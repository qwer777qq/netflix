"""Offline, speech-first showhost edit decisions. No live chat or automatic publishing."""
import copy
import re
from pathlib import Path

from . import lecture, pipeline, showhost_prompts, spec

HANDOFF = "확인한 정보가 없어 담당자에게 확인을 요청하겠습니다."
SIZES = {"portrait": (1080, 1920), "landscape": (1920, 1080)}
ROLES = ("opening", "feature", "question", "answer", "resume", "close")


def template():
    return {
        "version": 1, "subject": "남색 머그 한 개", "identity": "진행자 한 명, 진녹색 셔츠",
        "setting": "왼쪽 창으로 부드러운 빛이 드는 주방", "host": "host.mp4",
        "start": 0, "format": "portrait", "quality": "uhd", "fps": 25, "font": None,
        "theme": {"accent": "#FFDB52", "background": "#101316", "text": "#FAFAF5"},
        "label": "예시 상품 · AI 연출", "spoken_srt": None, "facts": {
            "handle": {"text": "손잡이에 손가락이 들어가는 모습을 보세요.",
                       "source": "사용 장면 원본에서 확인", "approved": False}},
        "shots": [
            {"end": 4, "role": "opening", "view": "host", "action": "머그 옆에서 카메라를 보고 가볍게 인사",
             "captions": [{"text": "컵을 고를 때 어디부터 보세요?"}]},
            {"end": 8, "role": "feature", "view": "host", "action": "손잡이 쪽으로 시선을 옮긴다",
             "captions": [{"text": "저는 손잡이부터 봐요."}]},
            {"end": 11, "role": "question", "view": "cutaway", "action": "머그 손잡이의 측면을 보여준다",
             "insert": {"file": "handle.mp4", "start": 0},
             "captions": [{"text": "손잡이가 얼마나 넓냐고요?"}]},
            {"end": 15, "role": "answer", "view": "cutaway", "fact": "handle",
             "action": "손잡이에 손가락을 넣어 들어 올린다",
             "insert": {"file": "handle.mp4", "start": 3}},
            {"end": 18, "role": "resume", "view": "host", "action": "잔을 내려놓고 카메라로 시선을 돌린다",
             "captions": [{"text": "다시 컵 모양을 볼게요."}]},
            {"end": 20, "role": "close", "view": "host", "action": "한 번 고개를 끄덕이고 동작을 멈춘다",
             "captions": [{"text": "어떤 모양이 편하세요?"}]}
        ]
    }


def _line(text, name):
    text = spec.text(text, name).strip()
    if any(ord(c) < 32 for c in text):
        raise ValueError(f"Expected one line in {name}")
    return text


def compile_plan(raw):
    spec.fields(raw, template(), "showhost")
    j = copy.deepcopy(raw)
    if type(j.get("version")) is not int or j["version"] != 1:
        raise ValueError("Expected showhost version 1")
    if j["format"] not in SIZES or j["quality"] not in ("hd", "uhd", "preview"):
        raise ValueError("Choose portrait/landscape and preview/hd/uhd")
    fps = j["fps"]
    if type(fps) is not int or fps not in (24, 25, 30, 50, 60):
        raise ValueError("Choose a supported integer frame rate")
    for name in ("subject", "identity", "setting", "host", "label"):
        _line(j[name], name)
    if j.get("font") is not None:
        spec.text(j["font"], "font")
    j.setdefault("font", None)
    if j.get("spoken_srt") is not None:
        _line(j["spoken_srt"], "spoken_srt")
    theme = j.setdefault("theme", {})
    defaults = template()["theme"]
    spec.fields(theme, defaults, "theme")
    for name, colour in defaults.items():
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", _line(theme.setdefault(name, colour), name)):
            raise ValueError("Use six-digit hex colours")
    spec.number(j["start"], "host start", 0, 86400)
    facts = j["facts"]
    if not isinstance(facts, dict):
        raise ValueError("Expected a fact dictionary")
    for key, f in facts.items():
        _line(key, "fact id")
        spec.fields(f, ("approved", "text", "source"), "fact")
        if type(f["approved"]) is not bool:
            raise ValueError("Approval must be a boolean")
        _line(f["text"], "fact text")
        if f["approved"]:
            _line(f["source"], "evidence")
    shots = j["shots"]
    if not isinstance(shots, list) or not 3 <= len(shots) <= 300:
        raise ValueError("Use 3..300 shots")
    frame, expected, questions = 0, None, []
    for i, s in enumerate(shots):
        spec.fields(s, ("end", "view", "role", "action", "insert", "captions", "fact", "protect", "heading"), "shot")
        if "heading" in s:
            _line(s["heading"], "heading")
        end = round(spec.number(s["end"], "shot end", 0, 14400) * fps)
        if end-frame < fps/2:
            raise ValueError("Use increasing shot boundaries at least half a second apart")
        _line(s["action"], "action")
        role = s["role"]
        if role not in ROLES or (role == "opening") != (i == 0) or (role == "close") != (i == len(shots)-1):
            raise ValueError("Start with opening and finish with close")
        if (expected and role != expected) or (not expected and role in ("answer", "resume")):
            raise ValueError("Keep question, answer and resume together")
        expected = {"question": "answer", "answer": "resume"}.get(role)
        if s["view"] not in ("host", "duet", "cutaway"):
            raise ValueError("Choose host, duet or cutaway")
        if s["view"] == "host":
            if "insert" in s:
                raise ValueError("Unexpected insert on a host shot")
        else:
            asset = s["insert"]
            spec.fields(asset, ("file", "scene_job", "start", "crop"), "insert")
            if ("file" in asset) == ("scene_job" in asset):
                raise ValueError("Choose exactly one insert file or local scene_job")
            if "scene_job" in asset:
                _line(asset["scene_job"], "local scene job")
                if role in ("question", "answer"):
                    raise ValueError("Use original evidence for Q&A, not a generated scene")
            else:
                _line(asset["file"], "insert file")
            spec.number(asset["start"], "insert start", 0, 86400)
            if "crop" in asset:
                x, y, w, h = _rect(asset["crop"], "crop")
                if any(v % 2 for v in (x, y, w, h)):
                    raise ValueError("Crop on even pixels")
        if "protect" in s:
            if not isinstance(s["protect"], list):
                raise ValueError("Expected protected rectangles")
            for rect in s["protect"]:
                x, y, w, h = _rect(rect, "protect")
                bw, bh = SIZES[j["format"]]
                if x+w > bw or y+h > bh:
                    raise ValueError("Protected rectangle outside design canvas")
        s.update(start_frame=frame, frames=end-frame, start=frame/fps, end=end/fps)
        if role == "answer":
            if "captions" in s:
                raise ValueError("Answer captions come only from the fact selector")
            key = s.get("fact")
            if key is not None:
                _line(key, "answer fact id")
            f = facts.get(key)
            if key is not None and not f:
                raise ValueError("Unknown fact id. Use null for an unanswered question")
            ok = bool(f and f["approved"])
            s["captions"] = [{"text": f["text"] if ok else HANDOFF}]
            s["resolution"] = "approved" if ok else "operator_review"
            if not ok:
                s["action"] = "확인되지 않은 정보는 말하거나 시연하지 않고 확인이 필요함을 알린다."
                s["heading"] = "확인 필요"
                s["view"] = "host"
                s.pop("insert", None)
            questions.append({"question": " ".join(c["text"] for c in shots[i-1]["captions"]),
                              "fact": key, "resolution": s["resolution"],
                              "source": f["source"] if ok else None, "resume_frame": end})
        elif "fact" in s:
            raise ValueError("Use fact only for answer")
        cues = s["captions"]
        if not isinstance(cues, list) or not 1 <= len(cues) <= 24:
            raise ValueError("Give each shot 1..24 spoken captions")
        cursor = frame
        for k, c in enumerate(cues):
            spec.fields(c, ("text", "end"), "caption")
            c["text"] = _line(c["text"], "caption")
            finish = end if k == len(cues)-1 and "end" not in c else round(
                spec.number(c["end"], "caption end", 0, 14400)*fps)
            if finish <= cursor or finish > end:
                raise ValueError("Captions must be ordered within their shot")
            c.update(start=cursor/fps, end=finish/fps)
            cursor = finish
        if cursor != end:
            raise ValueError("Finish captions on the shot boundary")
        frame = end
    if not any(s["view"] != "host" for s in shots) or not any(s["view"] != "cutaway" for s in shots):
        raise ValueError("Show both the host and a product or demonstration")
    return j, questions


def _rect(values, name):
    if not isinstance(values, list) or len(values) != 4 or any(type(v) is not int or v < 0 for v in values) or min(values[2:]) <= 0:
        raise ValueError(f"Invalid {name} rectangle")
    return values


def write_plan(j, questions, out):
    pipeline.save(out/"timeline.json", {"shots": j["shots"], "questions": questions, "fps": j["fps"]})
    for name, content in showhost_prompts.scripts(j, j["shots"]).items():
        (out/name).write_text(content+"\n", encoding="utf8")
    cues = [c for s in j["shots"] for c in s["captions"]]
    (out/"subtitles.srt").write_text("\n\n".join(
        f"{i}\n{lecture.subtitle_time(c['start'])} --> {lecture.subtitle_time(c['end'])}\n{c['text']}"
        for i, c in enumerate(cues, 1))+"\n", encoding="utf8")


def check_dialogue(j, srt):
    """Check a supplied transcript of the selected take. No speech recognition implied."""
    def stamp(t):
        h, m, s, ms = (int(v) for v in re.split("[:,.]", t))
        return 3600*h+60*m+s+ms/1000

    reference = re.split(r"\n\s*\n", Path(srt).read_text(encoding="utf-8-sig").strip())
    cues = [c for s in j["shots"] for c in s["captions"]]
    if len(reference) != len(cues):
        raise ValueError("Host transcript cue count differs")
    for idx, (block, cue) in enumerate(zip(reference, cues), 1):
        lines = block.splitlines()
        if len(lines) < 3 or not re.fullmatch(r"\d+:\d\d:\d\d[,.]\d{3} --> \d+:\d\d:\d\d[,.]\d{3}", lines[1]):
            raise ValueError(f"Invalid SRT cue {idx}")
        a, b = map(stamp, lines[1].split(" --> "))
        delta = max(abs(a-cue["start"]), abs(b-cue["end"]))
        if delta > 1/j["fps"]+.001 or " ".join(lines[2:]).split() != cue["text"].split():
            raise ValueError(f"Reconcile speech and subtitle cue {idx} before rendering")


def plan(path, out):
    j, questions = compile_plan(pipeline.read(path))
    out = Path(out)
    out.mkdir(exist_ok=False, parents=True)
    write_plan(j, questions, out)
    return out/"timeline.json"
