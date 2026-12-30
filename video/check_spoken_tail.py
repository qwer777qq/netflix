"""Optional end-of-sentence check with a local faster-whisper model and no network."""
import argparse
import os
from pathlib import Path
import unicodedata

from .workflow import media, pipeline


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC",text).casefold() if c.isalnum())


def check(expected, observed):
    target = normalized(expected)
    return len(target) >= 2 and normalized(observed).endswith(target)


def recognize(file, dest):
    from faster_whisper import WhisperModel
    import numpy as np
    directory = Path(os.environ["NETFLIX_ASR_DIR"])
    if not directory.is_dir() or not (directory/"model.bin").is_file():
        raise ValueError("Supply a local faster-whisper model directory")
    device = os.getenv("NETFLIX_ASR_DEVICE","cpu")
    model = WhisperModel(str(directory),device=device,local_files_only=True,
                         compute_type="float16" if device=="cuda" else "int8")
    raw = media.run(["ffmpeg","-v","error","-xerror","-sseof","-12","-i",file,
                     "-map","0:a:0","-ar",16000,"-ac",1,"-f","f32le","-"], binary=True)
    x = np.frombuffer(raw,dtype="<f4")
    if not len(x):
        raise ValueError("Empty audio")
    spans, language = model.transcribe(np.pad(x,(4000,16000)),beam_size=5,
                                       condition_on_previous_text=False,temperature=0)
    text = "".join(s.text for s in spans).strip()
    pipeline.save(dest,dict(language=language.language, text=text))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file",type=Path)
    p.add_argument("out",type=Path)
    args = p.parse_args()
    if args.out.exists():
        p.error("Select a new report file")
    recognize(args.file,args.out)
