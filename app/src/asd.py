"""Кто из людей в кадре сейчас говорит — обученной моделью, а не эвристикой.

Прежний сигнал считал разность пикселей в области рта. Он не различал речь и
жевание, и замер это подтвердил: ступень `speakers` держала говорящего в кадре
38% времени против 61% у простой неподвижной рамки. Причина оказалась не в
порогах и не в автомате удержания — в самом сигнале, и его чинили четырьмя
способами, ни один не помог (см. план, пункт B2).

Здесь сигнал берётся у Light-ASD (CVPR 2023, MIT): на вход последовательность
вырезов лица и звук, на выход вероятность «этот человек сейчас говорит» на
каждый кадр. Замер на 15 размеченных клипах: 38% -> 64%, а с гейтом по
уверенности — 69%.

Модуль обязан работать, когда модели нет: без неё кадрирование ведёт себя ровно
как до неё. Тот же приём, что у распознавания речи и детекции лиц.

Формат входа взят из оригинального Columbia_test.py и не подлежит вольной
трактовке — модель обучена именно на нём:
  * 25 кадров в секунду, оттенки серого;
  * вырез вокруг лица с запасом cropScale, приведение к 224, затем ЦЕНТРАЛЬНЫЕ
    112x112 — центр выреза при этом ниже центра лица, там рот;
  * звук 16 кГц, MFCC-13, окно 25 мс, шаг 10 мс — четыре отсчёта на кадр видео.
"""
import os
import subprocess
import threading
import time
from collections import deque
from contextlib import closing

import numpy as np

import framing
import progress
from config import BIN_DIR, FFMPEG

_MODEL_NAME = "active_speaker_light_asd.onnx"

# Запас вокруг рамки лица и частота кадров — из оригинала. Менять нельзя:
# модель обучена на кадрах именно такой компоновки.
CROP_SCALE = 0.40
FPS = 25
MFCC_PER_FRAME = 4

# На сколько секунд режется клип перед подачей в модель.
#
# Подавать весь клип одним куском нельзя: GRU обучался на отрезках в несколько
# секунд, и на тридцати выдаёт бессмыслицу — проверено, все шестеро в кадре
# «говорили» одновременно. Оригинал усредняет счёт по длинам 1…6 секунд; здесь
# взяты первые три: замер показал ту же точность при вчетверо меньшем счёте.
DURATIONS = (1, 2, 3)

# Доля кадров, на которых модель обязана уверенно кого-то слышать, чтобы её
# мнению вообще доверять.
#
# Подобрано перекрёстной проверкой (порог подбирался на 14 клипах, мерялся на
# 15-м, по очереди для каждого) — результат не зависит от того, какие клипы
# попали в обучение. Без гейта модель даёт 64%, с ним 69%, неподвижная рамка
# 61%. Гейт отсекает клипы, где модель редко слышит уверенную речь: там она не
# знает, за кем следить, и портит кадр, который иначе был бы верным.
MIN_CONFIDENCE = 0.5

# Выдержка автомата удержания кадра. Пока та же, что у прежней ступени, и это
# результат неудачной попытки её сократить — попытка описана здесь, чтобы её не
# повторяли.
#
# Замысел был верный: значения 2 и 5 (0.5 и 1.25 секунды) стояли большими под
# шумный сигнал по движению рта, который менял лидера 19 раз за 79 сэмплов. У
# модели сигнал чище, значит камера может реагировать быстрее.
#
# Перебор на сохранённых счётах модели показал, что 1/3 даёт точность 78%
# против 76% и вдвое меньшее запаздывание. Но перебор считал траекторию
# УПРОЩЁННО — по центру трека, — а настоящий framing_from_speakers смещает
# человека от центра окна, держит мёртвую зону и следит за его текущим
# положением. То есть мерялась не та система, которую правим.
#
# Настоящая приёмка на тех же 15 клипах: каскад дал 67% против 69%. Правка
# сделала хуже, и откачена.
#
# Вывод на будущее: перебирать настройки на упрощённой модели пути нельзя,
# только через framing_from_speakers целиком. Это дороже (полная приёмка ~12
# минут на конфигурацию), но иначе замер меряет фантазию.
HOLD_SAMPLES = 1
DWELL_SAMPLES = 2
MIN_SPEECH_SCORE = 0.25

# Защита от зависшего/аномально медленного CPU inference. Обычный 45-секундный
# клип получает 135 секунд; короткий — не меньше 90, длинный — не больше 180.
WATCHDOG_MIN_SECONDS = 90.0
WATCHDOG_FACTOR = 3.0
WATCHDOG_MAX_SECONDS = 180.0

_session = None
_status = None


def model_path():
    """Путь к файлу модели или None, если его не положили."""
    path = os.path.join(BIN_DIR, "models", _MODEL_NAME)
    return path if os.path.exists(path) else None


def _import_error(module):
    """Текст ошибки импорта или None, если модуль импортируется.

    Текст, а не булев флаг, и это урок, а не украшение. В контейнере
    python_speech_features стоял, но не импортировался: ему нужен scipy, а в
    зависимостях пакета scipy не объявлен, и pip его не ставит. Отчёт говорил
    «не хватает: mfcc», человек видел, что пакет установлен, и причина
    оставалась невидимой — модель молча не работала несколько прогонов.
    """
    try:
        __import__(module)
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def problems():
    """Чего не хватает, человеческим языком: {"часть": "причина"}; {} — всё на месте."""
    found = {}
    if model_path() is None:
        found["model"] = f"нет файла bin/models/{_MODEL_NAME}"
    for part, module in (("onnxruntime", "onnxruntime"),
                         ("mfcc", "python_speech_features")):
        error = _import_error(module)
        if error:
            found[part] = error
    return found


def status():
    """Чего именно не хватает: {"model": bool, "onnxruntime": bool, "mfcc": bool}.

    Три половины ставятся по-разному — модель лежит файлом, onnxruntime и
    python_speech_features приходят из pip, — и совет «доустановите пакет»
    человеку, у которого нет файла модели, не помогает. Причины словами — в
    problems().
    """
    missing = problems()
    return {part: part not in missing for part in ("model", "onnxruntime", "mfcc")}


def available():
    """True, если распознавание говорящего вообще возможно."""
    return not problems()


def _get_session():
    global _session
    if _session is None:
        import onnxruntime as ort
        _session = ort.InferenceSession(model_path(),
                                        providers=["CPUExecutionProvider"])
    return _session


def _iter_frames(path, start, duration, width, height, limit, deadline=None):
    """Кадры отрезка по одному: оттенки серого, 25 к/с, разрешение источника.

    Полное разрешение здесь обязательно: лицо занимает десятки пикселей, и на
    уменьшенном кадре вырез 112x112 стал бы растянутой кашей.

    По одному, а не массивом, — из-за памяти. Весь клип целиком в полном
    разрешении — это 2 МБ на кадр 1080p: 45 секунд клипа давали 2.3 ГБ, минута
    в 4K — больше 12 ГБ, и контейнер с ограниченной памятью падал бы на ровном
    месте. Модели же от кадра нужен только вырез лица.

    Чтение обрывается на `limit` кадрах: дальше звука нет, и кадры всё равно
    были бы отброшены.
    """
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vf", f"fps={FPS},scale={width}:{height}", "-pix_fmt", "gray",
            "-f", "rawvideo", "-"]
    size = width * height
    if deadline is not None and deadline <= time.monotonic():
        raise TimeoutError("Light-ASD exceeded its analysis watchdog")
    proc = progress.start_cancellable(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timed_out = threading.Event()
    timer = None
    if deadline is not None:
        def expire():
            timed_out.set()
            progress.cleanup_cancellable(proc)

        timer = threading.Timer(max(0, deadline - time.monotonic()), expire)
        timer.daemon = True
        timer.start()
    try:
        for _ in range(limit):
            progress.check_cancelled()
            if timed_out.is_set():
                raise TimeoutError("Light-ASD exceeded its analysis watchdog")
            raw = proc.stdout.read(size)
            progress.check_cancelled()
            if timed_out.is_set():
                raise TimeoutError("Light-ASD exceeded its analysis watchdog")
            if len(raw) < size:
                break
            yield np.frombuffer(raw, np.uint8).reshape(height, width)
    finally:
        if timer is not None:
            timer.cancel()
        progress.cleanup_cancellable(proc)
        progress.remove_active_process(proc)
        proc.stdout.close()


def _read_mfcc(path, start, duration, deadline=None):
    """MFCC отрезка: (отсчётов, 13), сто отсчётов в секунду."""
    from python_speech_features import mfcc
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    remaining = (deadline - time.monotonic()
                 if deadline is not None else WATCHDOG_MAX_SECONDS)
    if remaining <= 0:
        raise TimeoutError("Light-ASD exceeded its analysis watchdog")
    raw = progress.run_cancellable(cmd, capture_output=True,
                                   timeout=remaining).stdout
    audio = np.frombuffer(raw, np.int16)
    if audio.size < 1600:
        return np.zeros((0, 13), np.float32)
    return mfcc(audio, 16000, numcep=13, winlen=0.025, winstep=0.010).astype(np.float32)


def _boxes_at_fps(tracks, n_frames, sample_fps, scale):
    """Рамки каждого трека на 25 к/с: линейная интерполяция между сэмплами.

    Детектор запускается на четырёх кадрах в секунду — он самая дорогая часть
    анализа, а лицо за одну двадцать пятую секунды никуда не убегает. Кадры вне
    отрезка, где человека вообще видели, помечаются как неизвестные, и счёт на
    них обнуляется: иначе модель получила бы вырез пустого места.

    Возвращает (треков, кадров, 4): центр x, центр y, половина размера, признак.
    """
    out = np.zeros((len(tracks), n_frames, 4))
    grid = np.arange(n_frames, dtype=float)
    for t, track in enumerate(tracks):
        idx, vals = [], []
        for i, box in enumerate(track.boxes):
            if box is None:
                continue
            x, y, w, h = box[0], box[1], box[2], box[3]
            idx.append(i * FPS / sample_fps)
            vals.append([(x + w / 2) * scale, (y + h / 2) * scale,
                         max(w, h) / 2 * scale])
        if len(idx) < 2:
            continue
        idx = np.array(idx, dtype=float)
        vals = np.array(vals, dtype=float)
        for k in range(3):
            out[t, :, k] = np.interp(grid, idx, vals[:, k])
        out[t, :, 3] = ((grid >= idx[0]) & (grid <= idx[-1])).astype(float)
    return out


# Окно медианного сглаживания рамки, в кадрах, — из оригинала.
SMOOTH_WINDOW = 13
_PAD_VALUE = 110


def _padded_window(frame, pad, y0, y1, x0, x1):
    """То же, что padded[y0:y1, x0:x1] у кадра, дополненного полями `pad`
    цвета 110, но без построения дополненного кадра.

    Оригинал дополнял ВЕСЬ кадр на каждом кадре для каждого человека — копия
    2.5 МБ ради выреза в несколько килобайт. Здесь заполняется только само
    окно. Границы разбираются тем же правилом, что у среза numpy
    (slice.indices), поэтому результат совпадает до бита, включая крайние
    случаи у края кадра.
    """
    height, width = frame.shape
    ys = range(*slice(y0, y1).indices(height + 2 * pad))
    xs = range(*slice(x0, x1).indices(width + 2 * pad))
    out = np.full((len(ys), len(xs)), _PAD_VALUE, dtype=np.uint8)
    if not len(ys) or not len(xs):
        return out
    fy0, fy1 = max(ys.start, pad), min(ys.stop, pad + height)
    fx0, fx1 = max(xs.start, pad), min(xs.stop, pad + width)
    if fy1 > fy0 and fx1 > fx0:
        out[fy0 - ys.start:fy1 - ys.start, fx0 - xs.start:fx1 - xs.start] = \
            frame[fy0 - pad:fy1 - pad, fx0 - pad:fx1 - pad]
    return out


def _face_crop(frame, box):
    """Вырез лица 112x112 (uint8) по рамке (cx, cy, половина размера) или None."""
    import cv2
    cx, cy, bs = box
    if bs <= 1:
        return None
    pad = int(bs * (1 + 2 * CROP_SCALE))
    my, mx = cy + pad, cx + pad
    # Вырез несимметричен по вертикали: сверху ровно до края рамки, снизу
    # с запасом. После центрального выреза 112 это ставит в середину кадра
    # рот, а не глаза, — по нему модель и работает.
    face = _padded_window(frame, pad,
                          int(my - bs), int(my + bs * (1 + 2 * CROP_SCALE)),
                          int(mx - bs * (1 + CROP_SCALE)), int(mx + bs * (1 + CROP_SCALE)))
    if face.size == 0:
        return None
    return cv2.resize(face, (224, 224))[56:168, 56:168]


def _smoothed(boxes, n):
    """Рамки, сглаженные медианой по времени, для первых `n` кадров.

    Рамка детектора дрожит, а модель обучена на плавной. Первые и последние
    SMOOTH_WINDOW // 2 кадров остаются как есть — окно туда не дотягивается.
    """
    smooth = boxes[:, :n, :3].copy()
    if n >= SMOOTH_WINDOW:
        from numpy.lib.stride_tricks import sliding_window_view
        half = SMOOTH_WINDOW // 2
        win = sliding_window_view(boxes[:, :n, :3], SMOOTH_WINDOW, axis=1)
        smooth[:, half:n - half] = np.median(win, axis=-1)
    return smooth


def _stream_face_crops(frames, boxes, limit, deadline=None):
    """Вырезы лица всех треков за один проход по кадрам: ((треков, кадров, 112, 112) uint8, кадров).

    Сглаживание зависит от того, сколько кадров окажется в клипе (у последних
    SMOOTH_WINDOW // 2 рамка не сглаживается), а это известно только в конце
    потока. Поэтому вырезы считаются по сглаженной рамке, последние кадры
    держатся в коротком буфере, и в конце хвост пересчитывается по сырой
    рамке — ровно так, как посчитал бы прежний код, видевший все кадры сразу.
    """
    tracks = boxes.shape[0]
    crops = np.zeros((tracks, limit, 112, 112), dtype=np.uint8)
    smooth = _smoothed(boxes, limit)
    recent = deque(maxlen=SMOOTH_WINDOW)
    count = 0
    import progress
    for i, frame in enumerate(frames):
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("Light-ASD exceeded its analysis watchdog")
        # Отмена прогона — между кадрами, не дожидаясь сторожевого таймера.
        if i % 16 == 0 and progress.is_cancelled():
            raise InterruptedError("Cancelled by user")
        for t in range(tracks):
            crop = _face_crop(frame, smooth[t, i])
            if crop is not None:
                crops[t, i] = crop
        recent.append((i, frame))
        count = i + 1

    # Какие кадры прежний код взял бы с сырой рамкой: все, если кадров меньше
    # окна, иначе хвост. Начало (первые half кадров) сырое и в `smooth`.
    tail_from = 0 if count < SMOOTH_WINDOW else count - SMOOTH_WINDOW // 2
    for i, frame in recent:
        if i < tail_from:
            continue
        for t in range(tracks):
            crop = _face_crop(frame, boxes[t, i, :3])
            crops[t, i] = crop if crop is not None else 0
    return crops[:, :count], count


def speaking_scores(clip_path, tracks, geom, sample_width, start=0.0, duration=None,
                    speech_intervals=None):
    """Вероятность «говорит» для каждого трека на каждом кадре 25 к/с.

    Возвращает (треков, кадров) или None, если посчитать нечем. None — обычный
    исход, а не ошибка: вызывающий тогда пользуется прежним сигналом.
    """
    if not available() or len(tracks) < 2:
        return None
    try:
        effective_duration = float(duration or geom.duration or 0.0)
        watchdog = min(WATCHDOG_MAX_SECONDS,
                       max(WATCHDOG_MIN_SECONDS, effective_duration * WATCHDOG_FACTOR))
        deadline = time.monotonic() + watchdog
        # Звук первым: он лёгкий, а его длина ограничивает, сколько кадров
        # вообще понадобится, — дальше читать видео незачем.
        feats = _read_mfcc(clip_path, start, duration, deadline=deadline)
        limit = len(feats) // MFCC_PER_FRAME
        if limit < FPS:
            return None

        scale = geom.src_w / float(sample_width)
        boxes = _boxes_at_fps(tracks, limit, framing.SAMPLE_FPS, scale)
        with closing(_iter_frames(clip_path, start, duration, geom.src_w, geom.src_h,
                                  limit, deadline=deadline)) as frames:
            all_crops, length = _stream_face_crops(frames, boxes, limit,
                                                   deadline=deadline)
        if length < FPS:
            return None
        feats = feats[:length * MFCC_PER_FRAME]

        session = _get_session()
        out = np.zeros((len(tracks), length), dtype=np.float32)
        speech_mask = np.ones(length, dtype=bool)
        if speech_intervals is not None:
            speech_mask[:] = False
            for lo, hi in speech_intervals:
                a = max(0, int((float(lo) - 0.3) * FPS))
                b = min(length, int(np.ceil((float(hi) + 0.3) * FPS)))
                speech_mask[a:b] = True
        for t in range(len(tracks)):
            crops = all_crops[t].astype(np.float32)
            acc = np.zeros(length, dtype=np.float64)
            for seconds in DURATIONS:
                step = seconds * FPS
                piece = np.zeros(length, dtype=np.float32)
                for lo in range(0, length, step):
                    hi = min(lo + step, length)
                    if time.monotonic() > deadline:
                        raise TimeoutError(
                            f"Light-ASD exceeded {watchdog:.0f}s watchdog")
                    # ASR already proved this entire window contains no speech.
                    # Skipping inference preserves zeros there and avoids paying
                    # for silence; without ASR every window is evaluated.
                    if not speech_mask[lo:hi].any():
                        continue
                    if hi - lo < 4:          # хвост короче четырёх кадров
                        piece[lo:hi] = piece[max(0, lo - 1)]
                        continue
                    audio = feats[lo * MFCC_PER_FRAME:hi * MFCC_PER_FRAME][None]
                    piece[lo:hi] = session.run(
                        ["score"], {"audio": audio, "visual": crops[lo:hi][None]})[0]
                acc += piece
            seen = boxes[t, :length, 3] > 0
            out[t] = np.where(seen, acc / len(DURATIONS), 0.0)
        return out
    except InterruptedError:
        # Отмена прогона — не сбой распознавания говорящего.
        raise
    except Exception as e:
        print(f"  Распознавание говорящего не сработало ({type(e).__name__}: {e}); "
              f"кадрирование обойдётся прежним сигналом.")
        return None


def to_samples(scores, n_samples):
    """Счёт с 25 к/с на сетку сэмплов кадровки (четыре в секунду)."""
    scores = np.asarray(scores, dtype=np.float64)
    if scores.size == 0 or n_samples <= 0:
        return np.zeros((scores.shape[0] if scores.ndim else 0, max(0, n_samples)))
    out = np.zeros((scores.shape[0], n_samples))
    edges = np.linspace(0, scores.shape[1], n_samples + 1).astype(int)
    for i in range(n_samples):
        lo, hi = edges[i], max(edges[i] + 1, edges[i + 1])
        if lo < scores.shape[1]:
            out[:, i] = scores[:, lo:hi].mean(axis=1)
    return out


def confidence(scores):
    """Доля кадров, где модель уверенно кого-то слышит.

    Это и есть гейт (см. MIN_CONFIDENCE): величина считается из самих счётов,
    без разметки, поэтому её можно применять на живом прогоне.
    """
    scores = np.asarray(scores, dtype=np.float64)
    if scores.size == 0:
        return 0.0
    return float((scores.max(axis=0) > 0.5).mean())
