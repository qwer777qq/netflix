FROM python:3.11-slim-bookworm AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 renderer \
    && install -d -o renderer -g renderer /data
WORKDIR /app
COPY video/requirements-server.txt video/requirements-lecture.txt ./video/
RUN pip install --no-cache-dir -r video/requirements-server.txt
COPY video/ ./video/
EXPOSE 8090
ENTRYPOINT ["python", "-m", "video.render_service"]
CMD ["api","--root","/data","--bind","0.0.0.0"]

FROM base AS generator
RUN pip install --no-cache-dir torch==2.5.1 --index-url https://download.pytorch.org/whl/cu121 \
    && pip install --no-cache-dir -r video/requirements-ltx.txt
USER renderer

FROM base AS performance
# Optional isolated face tracker and audio-visual evaluator. Supply licensed
# SyncNet files through a read-only mount. They never enter the build context.
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/* \
    && python -m venv /opt/face && python -m venv /opt/sync \
    && /opt/face/bin/pip install --no-cache-dir mediapipe==0.10.21 opencv-contrib-python==4.11.0.86 numpy==1.26.4 \
    && /opt/sync/bin/pip install --no-cache-dir torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu \
    && /opt/sync/bin/pip install --no-cache-dir numpy==1.26.4 opencv-python-headless==4.11.0.86 scipy==1.15.3 python_speech_features==0.6
ENV NETFLIX_FACE_PYTHON=/opt/face/bin/python NETFLIX_SYNC_PYTHON=/opt/sync/bin/python \
    MPLCONFIGDIR=/tmp/mpl NETFLIX_SYNC_ROOT=/models/sync
USER renderer

FROM base AS runtime
USER renderer
