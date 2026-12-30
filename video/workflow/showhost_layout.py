"""Type and camera placement in design pixels. Render type at delivery resolution."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .showhost import SIZES

HEADINGS = {"opening": "오늘의 주제", "feature": "가까이 보기", "question": "궁금한 점",
            "answer": "이렇게 해요", "resume": "다시 보기", "close": "마무리"}
LABELS = {"opening": "소개", "feature": "살펴보기", "question": "질문",
          "answer": "답변", "resume": "적용", "close": "정리"}


def output(job):
    scale = {"preview": 2/3, "hd": 1, "uhd": 2}[job["quality"]]
    w, h = SIZES[job["format"]]
    return dict(width=round(w*scale), height=round(h*scale), fps=job["fps"])


def slots(job, shot):
    w, h = SIZES[job["format"]]
    if shot["view"] != "duet":
        return {shot["view"]: (0, 0, w, h)}
    if w < h:
        return {"cutaway": (0, 124, w, 940), "host": (444, 1104, 504, 284)}
    return {"cutaway": (44, 138, 1212, 684), "host": (1300, 366, 560, 316)}


def overlap(a, b):
    x, y, w, h = a
    u, v, m, n = b
    return x < u+m and u < x+w and y < v+n and v < y+h


def fit_lines(text, font, limit):
    """Prefer a balanced pair of lines, keeping words and number units together."""
    if font.getlength(text) <= limit:
        return [text]
    splits = [(text[:i], text[i+1:]) for i, c in enumerate(text) if c == " "]
    choices = [(abs(font.getlength(a)-font.getlength(b)), a, b)
               for a, b in splits if a and b and max(font.getlength(a), font.getlength(b)) <= limit]
    if not choices:
        return []
    _, a, b = min(choices)
    return [a, b]


def graphics(job, shot, font_path, folder, number):
    """Return timed overlay descriptors. No subtitle text is interpolated into FFmpeg."""
    w, h = SIZES[job["format"]]
    k = output(job)["width"]/w
    portrait = w < h
    overlays = []
    accent, ink, paper = (job["theme"][key] for key in ("accent", "background", "text"))

    def px(value):
        return int(round(value*k))

    def font(size):
        return ImageFont.truetype(str(font_path), px(size))

    def plate(box, name, painter, span=None):
        if any(overlap(box, rect) for rect in shot.get("protect", [])):
            raise ValueError(f"Shot {number}: {name} overlaps a protected area")
        x, y, width, height = box
        image = Image.new("RGBA", (px(width), px(height)))
        painter(ImageDraw.Draw(image))
        path = Path(folder)/f"layer-{number}-{name}.png"
        image.save(path)
        overlays.append((path, px(x)//2*2, px(y)//2*2, span))

    def header(d):
        face = font(34)
        counter = f"{number:02d} / {len(job['shots']):02d}"
        label = job["label"]
        if "scene_job" in shot.get("insert", {}) and "AI 연출" not in label:
            label = "AI 연출   /   " + label
        if face.getlength(label)+font(28).getlength(counter) > px(w-254):
            raise ValueError("Shorten the programme label")
        d.rounded_rectangle((0, 0, px(w-144)-1, px(80)-1), px(18), fill=ink)
        d.rounded_rectangle((px(24), px(23), px(32), px(57)), px(4), fill=accent)
        d.text((px(54), px(38)), label, font=face, fill=paper, anchor="lm")
        d.text((px(w-170), px(38)), counter,
               font=font(28), fill=accent, anchor="rm")

    plate((60, 22, w-144, 80), "header", header)
    if shot["view"] == "duet":
        def heading(d):
            text = shot.get("heading", HEADINGS[shot["role"]])
            face = font(54)
            pair = fit_lines(text, face, px(346 if portrait else 544))
            if not pair:
                raise ValueError(f"Shorten shot {number} heading")
            d.text((0, px(26)), LABELS[shot["role"]], font=font(32), fill=accent, anchor="lm")
            for i, line in enumerate(pair):
                d.text((0, px(92+68*i)), line, font=face, fill=paper, anchor="lm")
        plate((64, 1150, 356, 210) if portrait else (1300, 144, 550, 210), "heading", heading)

    for index, cue in enumerate(shot["captions"]):
        max_width = 854 if portrait else 1552
        if len(cue["text"]) > 120:
            raise ValueError("Split long captions into shorter speech units")
        for size in range(62 if portrait else 54, 43, -2):
            face = font(size)
            lines = fit_lines(cue["text"], face, px(max_width-56))
            if lines:
                break
        else:
            raise ValueError(f"Shot {number}: split this cue to keep it readable")
        height = len(lines)*(size+16)+28
        box = ((w-max_width)//2-(28 if portrait else 0),
               (1530 if portrait else 922)-height//2, max_width, height)

        def caption(d):
            d.rounded_rectangle((0, 0, px(max_width)-1, px(height)-1), px(20), fill=ink+"f4")
            for i, line in enumerate(lines):
                y = 14+(i+.5)*(size+16)-2
                d.text((px(max_width/2), px(y)), line, font=face, anchor="mm",
                       fill=accent if shot["role"] == "question" else paper)

        span = tuple(round(cue[key]*job["fps"])-shot["start_frame"] for key in ("start", "end"))
        plate(box, f"cue-{index}", caption, span)
    return overlays
