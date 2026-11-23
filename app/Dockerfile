# --- ffmpeg -------------------------------------------------------------------
# Debian's ffmpeg (7.1.x) mishandles Twitch VODs containing DMCA-muted
# segments: seeking deep into such a stream yields an EMPTY file. Verified on
# the same VOD and time range — Debian ffmpeg produced 261 bytes, a current
# build produced 13 MB. So use a pinned static build instead of the distro one.
#
# The build is BtbN's — the same family as bin/ffmpeg.exe used locally
# (master, late August 2026) — and it carries NVENC, which the previous static
# build did not: without it the container encoded with libx264 while a local
# run on the same machine used the GPU, 2.5x faster (see src/encoder.py).
# NVENC still needs a GPU at run time; without one encoder.py probes, fails and
# falls back to libx264, exactly as it does locally.
#
# The month-end autobuild is used on purpose: BtbN keeps those for years, the
# daily ones only for a couple of weeks. The checksum is from the release page.
FROM python:3.13-slim AS ffmpeg
ARG FFMPEG_URL=https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-08-31-13-27/ffmpeg-N-126342-gf88b741dbf-linux64-gpl.tar.xz
ADD --checksum=sha256:d1cf19f669510448f18a4cffcdbd8fa9592ee7c15c92feb5b96ad7e9ccc30114 ${FFMPEG_URL} /tmp/ffmpeg.tar.xz
RUN python -c "import tarfile; tarfile.open('/tmp/ffmpeg.tar.xz').extractall('/tmp/ffmpeg', filter='data')" \
    && mkdir /out && cp /tmp/ffmpeg/*/bin/ffmpeg /tmp/ffmpeg/*/bin/ffprobe /out/


# --- интерфейс -----------------------------------------------------------------
# React-приложение лежит рядом с app/, в ../frontend: compose передаёт его как
# отдельный контекст сборки `frontend-src` (additional_contexts). Копируются
# только исходники — node_modules и dist с хоста в образ не попадают.
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY --from=frontend-src package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
# tsconfig.json — рядом с vite.config.js: приложение импортирует .ts, и сборка
# образа должна видеть те же настройки, что локальная.
COPY --from=frontend-src index.html vite.config.js tsconfig.json ./
COPY --from=frontend-src public/ ./public/
COPY --from=frontend-src src/ ./src/
ARG VITE_MUSIC_TRENDS_ENABLED=true
ENV VITE_MUSIC_TRENDS_ENABLED=${VITE_MUSIC_TRENDS_ENABLED}
RUN npm run build


FROM python:3.13-slim

COPY --from=ffmpeg /out/ffmpeg /out/ffprobe /usr/local/bin/

# ffmpeg fetches HLS segments over HTTPS, so it needs the CA bundle.
#
# Captions are burned with the project's own font (assets/fonts, copied below),
# the same file a local run uses — see src/subtitles.py. Liberation and Noto
# stay as fallbacks for text the project font has no glyphs for.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates fonts-liberation fonts-noto libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Every requirements file starts with `-c constraints.txt`: the image gets the
# exact versions a local install gets. Before, nothing was pinned and the two
# drifted apart on their own.
COPY constraints.txt requirements.txt requirements-asr.txt requirements-asr-gpu.txt \
     requirements-cv.txt requirements-ml.txt requirements-asd.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Speech recognition (faster-whisper) is enabled by default.
# Disable with: docker compose build --build-arg WITH_ASR=false
ARG WITH_ASR=true

ARG WITH_ML=false
RUN if [ "$WITH_ML" = "true" ]; then pip install --no-cache-dir -r requirements-ml.txt; fi
RUN if [ "$WITH_ASR" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asr.txt; \
    fi

# CUDA runtime for speech recognition on the GPU (~1.3 GB), on by default so
# the container transcribes the way a local run on the same machine does.
#
# This is about results, not only speed: on the GPU speech.py uses batched
# decoding without an initial prompt, on the CPU sequential decoding with one
# (the asymmetry is measured, see speech.py and the roadmap, item A6). The
# same clip therefore gets different subtitles and different cut points on
# CPU and on GPU — a container stuck on the CPU was a different product.
#
# Without a GPU at run time the libraries simply go unused: speech.py probes
# CUDA and falls back to the CPU. A CPU-only host can skip the download:
#   docker compose -f docker-compose.yml -f docker-compose.cpu.yml up --build
ARG WITH_GPU=true
RUN if [ "$WITH_GPU" = "true" ] && [ "$WITH_ASR" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asr-gpu.txt; \
    fi
# The pip wheels put cuBLAS and cuDNN under site-packages/nvidia/*/lib, where
# the Linux loader does not look. On Windows speech.py extends PATH at run
# time; on Linux the loader reads LD_LIBRARY_PATH once, at process start, so it
# has to be set here. Directories that do not exist (CPU image) are ignored.
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.13/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.13/site-packages/nvidia/cudnn/lib
# `video` is what exposes the NVENC library (libnvidia-encode) to the
# container; the default set (compute, utility) is enough for CUDA only.
ENV NVIDIA_DRIVER_CAPABILITIES=compute,video,utility

# Face detection for vertical framing (rung 2b), on by default like ASR.
# Disable with: docker compose build --build-arg WITH_CV=false
# The YuNet model is NOT installed by pip — see requirements-cv.txt. It is
# committed in bin/models and baked in by the COPY below, so a clean clone
# builds an image with face framing; compose also mounts that folder. Without
# it (or without opencv) the framing degrades to rung 2a and says so in the
# run report and in /api/ready (checks.workers.*.faces), instead of failing.
ARG WITH_CV=true
RUN if [ "$WITH_CV" = "true" ]; then \
        pip install --no-cache-dir -r requirements-cv.txt; \
    fi

# Active speaker detection: кто из людей в кадре сейчас говорит.
# Отключается так же: docker compose build --build-arg WITH_ASD=false
#
# Даёт заметно лучшее кадрирование на разговорах (замер на 15 размеченных
# клипах: 61% -> 69% времени речи с говорящим в кадре). Требует детекции лиц —
# модели надо знать, где лица, — поэтому ставится только вместе с ней.
#
# Слой обязан ПРОВЕРИТЬ, что модель заработала, а не только поставить пакеты:
# однажды python_speech_features встал без scipy, импорт падал, и модель
# несколько прогонов молча не работала, хотя сборка прошла без единой ошибки.
# Теперь такая сборка падает здесь же, с настоящей причиной в журнале.
ARG WITH_ASD=true
RUN if [ "$WITH_ASD" = "true" ] && [ "$WITH_CV" = "true" ]; then \
        pip install --no-cache-dir -r requirements-asd.txt \
        && python -c "import onnxruntime, python_speech_features.base"; \
    fi

# Продуктовая база: SQLAlchemy, Alembic, драйвер Postgres, настройки.
# Без ARG, в отличие от ASR и CV: отключаемая база означала бы конфигурацию
# без аккаунтов, которую никто не собирается поддерживать.
#
# Стоит последней из установок намеренно: набор лёгкий и меняется чаще
# остальных, а слой перед ним — библиотеки CUDA на 1.3 ГБ. Поставь её выше,
# и правка одной строки в requirements-db.txt пересобирала бы их заново.
#
# Файлы этих зависимостей копируются здесь, а не в общем COPY наверху: там
# любой новый файл менял слой, на котором стоят все установки ниже, и
# добавление requirements-storage.txt пересобирало библиотеки CUDA заново.
COPY requirements-db.txt requirements-auth.txt requirements-queue.txt requirements-storage.txt ./
RUN pip install --no-cache-dir -r requirements-db.txt -r requirements-auth.txt -r requirements-queue.txt -r requirements-storage.txt

COPY app.py settings.py prod_secrets.py db.py sources.py disk_capacity.py cli.py worker.py publication_worker.py stream_watcher.py run.py export_training.py train_ranker.py enrich_dataset.py ./
COPY api/ ./api/
COPY auth/ ./auth/
COPY blobs/ ./blobs/
COPY jobs/ ./jobs/
COPY models/ ./models/
# Журнал, разбор падений и метрики: нужны и API, и воркеру.
COPY obs/ ./obs/
# Миграции едут в образ: накат схемы (docker compose --profile migrate) должен
# работать и там, где исходников на хосте нет вовсе.
COPY alembic.ini ./
COPY migrations/ ./migrations/
COPY src/ ./src/
COPY --from=frontend /frontend/dist/ ./dist/
COPY assets/fonts/ ./assets/fonts/
# Models are baked in so an image deployed without the compose mount still
# frames the way the development setup does. The speaker model is committed;
# YuNet is copied when it is present in the checkout; active ML ranker is bundled.
COPY bin/models/ ./bin/models/

# Both are mounted as volumes in docker-compose.yml so results and the
# (expensive) chat scan survive the container being recreated.
RUN mkdir -p /app/output /app/cache

# Keep any downloaded speech model inside the mounted cache volume.
ENV HF_HOME=/app/cache/huggingface

# Работа идёт не от root (8.2 плана). Для локального инструмента это было
# обычным делом, для сервиса — лишний риск: по ссылке постороннего человека
# здесь запускаются yt-dlp и ffmpeg, то есть разбор чужих файлов чужим кодом.
# Ошибка в этом коде от root стоит всей машины, от обычного пользователя —
# содержимого двух папок.
#
# Владелец папок назначается здесь, до тома: пустой том при первом
# подключении наследует права каталога из образа. Том, созданный РАНЬШЕ этой
# правки, остаётся за root — его надо переназначить руками, об этом написано
# в docs/DEPLOY.md.
# Домашняя папка нужна не для удобства: matplotlib, fontconfig и прочие
# библиотеки кладут в неё свои кеши и при `--no-create-home` ругаются в
# журнал при каждом прогоне («Permission denied: '/home/peakclip'»), а часть
# из них на этом и падает. Папка лежит в образе, а не в томе: том может быть
# создан раньше, и тогда её в нём просто не окажется.
RUN groupadd --gid 10001 peakclip \
	&& useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin peakclip \
	&& chown -R peakclip:peakclip /app/output /app/cache /home/peakclip
ENV HOME=/home/peakclip MPLCONFIGDIR=/home/peakclip/.config/matplotlib
USER 10001:10001

ENV PEAKCLIP_PORT=8420
EXPOSE 8420

# app.py honours PEAKCLIP_PORT, so both the container and a bare `py app.py`
# use the same port logic.
CMD ["python", "app.py"]
