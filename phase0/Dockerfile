FROM python:3.13-slim

# Debian's ffmpeg (7.1.x) mishandles Twitch VODs containing DMCA-muted
# segments: seeking deep into such a stream yields an EMPTY file. Verified on
# the same VOD and time range — Debian ffmpeg produced 261 bytes, a current
# build produced 13 MB. So use a pinned static build instead of the distro one.
COPY --from=mwader/static-ffmpeg:9.0.1 /ffmpeg /ffprobe /usr/local/bin/

# ffmpeg fetches HLS segments over HTTPS, so it needs the CA bundle.
#
FROM python:3.13-slim

# Debian's ffmpeg (7.1.x) mishandles Twitch VODs containing DMCA-muted
# segments: seeking deep into such a stream yields an EMPTY file. Verified on
# the same VOD and time range — Debian ffmpeg produced 261 bytes, a current
# build produced 13 MB. So use a pinned static build instead of the distro one.
COPY --from=mwader/static-ffmpeg:9.0.1 /ffmpeg /ffprobe /usr/local/bin/

# ffmpeg fetches HLS segments over HTTPS, so it needs the CA bundle.
#
# Fonts are required, not cosmetic: burned-in subtitles are rendered by libass,
# the image ships no fonts at all, and the Windows faces used in local dev are
# not redistributable. src/subtitles.py lists LiberationSans-Bold as its Linux
# candidate and hands the file to libass through `fontsdir` — keep the package
# and the path (/usr/share/fonts/truetype/liberation) in step with FONT_DIRS
# there, or captions silently fall back to whatever libass can find.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates fonts-liberation fonts-noto libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-asr.txt requirements-ml.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# The experimental local LightGBM comparison is independent from Ollama and
# remains optional so the regular clipping image stays small.
ARG WITH_ML=false
RUN if [ "$WITH_ML" = "true" ]; then \
        pip install --no-cache-dir -r requirements-ml.txt; \
    fi

# Speech recognition is off by default: it roughly triples the image and pulls
# a ~150 MB model at first use. Enable with:
#   docker compose build --build-arg WITH_ASR=true
ARG WITH_ASR=false
RUN if [ "$WITH_ASR" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asr.txt; \
    fi

COPY app.py run.py export_training.py train_ranker.py ./
COPY src/ ./src/
COPY web/ ./web/

# Both are mounted as volumes in docker-compose.yml so results and the
# (expensive) chat scan survive the container being recreated.
RUN mkdir -p /app/output /app/cache

# Keep any downloaded speech model inside the mounted cache volume.
ENV HF_HOME=/app/cache/huggingface

ENV PEAKCLIP_PORT=8420
EXPOSE 8420

# app.py honours PEAKCLIP_PORT, so both the container and a bare `py app.py`
# use the same port logic.
CMD ["python", "app.py"]
