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

FROM base AS runtime
USER renderer
