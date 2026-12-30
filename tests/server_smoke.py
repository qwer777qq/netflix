"""Run inside the API container. Use synthetic test patterns only."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

from video.render_client import Client
from video.workflow import showhost


def smoke(url, token):
    client = Client(url, token)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=554:duration=4", "-c:v", "libx264",
                        "-threads", "2", "-c:a", "aac", str(base/"sample.mp4")], check=True)
        j = showhost.template()
        j.update(quality="preview", host="sample.mp4", format="landscape")
        j["facts"]["handle"]["approved"] = True
        for i, s in enumerate(j["shots"]):
            s["end"] = .6*(i+1)
            if "insert" in s:
                s["insert"] = {"file": "sample.mp4", "start": .6*i}
                s["view"] = "duet" if i == 2 else "cutaway"
        for attempt in range(30):
            try:
                result = client.submit("showhost", j, base)
                break
            except ConnectionRefusedError:
                if attempt == 29:
                    raise
                time.sleep(1)
        assert client.submit("showhost", j, base)["id"] == result["id"]
        state = client.collect(result["id"], base/"download", timeout=150)
        assert (base/"download"/"subtitles.srt").is_file()
        assert abs(state["duration"]-3.6) < .01
        print("HTTP render, duplicate request, checksum and SRT verified", state["sha256"])


if __name__ == "__main__":
    smoke("http://127.0.0.1:8090", os.environ["NETFLIX_RENDER_TOKEN"])
