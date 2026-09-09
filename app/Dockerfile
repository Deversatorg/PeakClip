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

COPY requirements.txt requirements-asr.txt requirements-cv.txt requirements-ml.txt requirements-asd.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Speech recognition (faster-whisper) is enabled by default.
# Disable with: docker compose build --build-arg WITH_ASR=false
ARG WITH_ASR=true

ARG WITH_ML=false
RUN if [ "$WITH_ML" = "true" ]; then pip install --no-cache-dir -r requirements-ml.txt; fi
RUN if [ "$WITH_ASR" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asr.txt; \
    fi

# Face detection for vertical framing (rung 2b), on by default like ASR.
# Disable with: docker compose build --build-arg WITH_CV=false
# The YuNet model is NOT installed by pip — see requirements-cv.txt. In
# compose it is mounted from bin/models; without it (or without opencv) the
# framing degrades to rung 2a and says so in the run report, instead of
# failing, and the form tells the user which half is missing.
ARG WITH_CV=true
RUN if [ "$WITH_CV" = "true" ]; then \
        pip install --no-cache-dir -r requirements-cv.txt; \
    fi

# Active speaker detection: кто из людей в кадре сейчас говорит.
# Отключается так же: docker compose build --build-arg WITH_ASD=false
#
# Даёт заметно лучшее кадрирование на разговорах (замер на 15 размеченных
# клипах: 61% -> 69% времени речи с говорящим в кадре). Требует детекции лиц —
# модели надо знать, где лица, — поэтому ставится только вместе с ней. Тянет
# scipy ради MFCC, это самая тяжёлая часть слоя. Без него каскад пропускает
# ступень и говорит об этом в отчёте прогона, а не падает.
#
# Сама модель (4 МБ) лежит в bin/models и монтируется томом, как YuNet.
ARG WITH_ASD=true
RUN if [ "$WITH_ASD" = "true" ] && [ "$WITH_CV" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asd.txt; \
    fi

COPY app.py run.py export_training.py train_ranker.py enrich_dataset.py ./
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
