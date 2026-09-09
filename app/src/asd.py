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

import numpy as np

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
HOLD_SAMPLES = 2
DWELL_SAMPLES = 5

_session = None
_status = None


def model_path():
    """Путь к файлу модели или None, если его не положили."""
    path = os.path.join(BIN_DIR, "models", _MODEL_NAME)
    return path if os.path.exists(path) else None


def status():
    """Чего именно не хватает: {"model": bool, "onnxruntime": bool, "mfcc": bool}.

    Три половины ставятся по-разному — модель лежит файлом, onnxruntime и
    python_speech_features приходят из pip, — и совет «доустановите пакет»
    человеку, у которого нет файла модели, не помогает.
    """
    try:
        import onnxruntime  # noqa: F401
        has_runtime = True
    except Exception:
        has_runtime = False
    try:
        import python_speech_features  # noqa: F401
        has_mfcc = True
    except Exception:
        has_mfcc = False
    return {"model": model_path() is not None,
            "onnxruntime": has_runtime, "mfcc": has_mfcc}


def available():
    """True, если распознавание говорящего вообще возможно."""
    return all(status().values())


def _get_session():
    global _session
    if _session is None:
        import onnxruntime as ort
        _session = ort.InferenceSession(model_path(),
                                        providers=["CPUExecutionProvider"])
    return _session


def _read_frames(path, start, duration, width, height):
    """Кадры отрезка в оттенках серого, 25 к/с, в разрешении источника.

    Полное разрешение здесь обязательно: лицо занимает десятки пикселей, и на
    уменьшенном кадре вырез 112x112 стал бы растянутой кашей.
    """
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vf", f"fps={FPS},scale={width}:{height}", "-pix_fmt", "gray",
            "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    n = len(raw) // (width * height)
    if n == 0:
        return np.empty((0, height, width), np.uint8)
    return np.frombuffer(raw[:n * width * height], np.uint8).reshape(n, height, width)


def _read_mfcc(path, start, duration):
    """MFCC отрезка: (отсчётов, 13), сто отсчётов в секунду."""
    from python_speech_features import mfcc
    cmd = [FFMPEG, "-v", "error"]
    if start:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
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


def _face_crops(frames, boxes, t):
    """Вырезы лица 112x112 для одного трека, компоновкой из оригинала."""
    import cv2
    n = len(frames)
    crops = np.zeros((n, 112, 112), dtype=np.float32)

    # Медиана по времени: рамка детектора дрожит, а модель обучена на плавной.
    smooth = boxes[t, :n, :3].copy()
    if n >= 13:
        from numpy.lib.stride_tricks import sliding_window_view
        win = sliding_window_view(boxes[t, :n, :3], 13, axis=0)
        smooth[6:n - 6] = np.median(win, axis=-1)

    for i in range(n):
        cx, cy, bs = smooth[i]
        if bs <= 1:
            continue
        pad = int(bs * (1 + 2 * CROP_SCALE))
        padded = np.pad(frames[i], ((pad, pad), (pad, pad)), constant_values=110)
        my, mx = cy + pad, cx + pad
        # Вырез несимметричен по вертикали: сверху ровно до края рамки, снизу
        # с запасом. После центрального выреза 112 это ставит в середину кадра
        # рот, а не глаза, — по нему модель и работает.
        face = padded[int(my - bs):int(my + bs * (1 + 2 * CROP_SCALE)),
                      int(mx - bs * (1 + CROP_SCALE)):int(mx + bs * (1 + CROP_SCALE))]
        if face.size == 0:
            continue
        face = cv2.resize(face, (224, 224))
        crops[i] = face[56:168, 56:168].astype(np.float32)
    return crops


def speaking_scores(clip_path, tracks, geom, sample_width, start=0.0, duration=None):
    """Вероятность «говорит» для каждого трека на каждом кадре 25 к/с.

    Возвращает (треков, кадров) или None, если посчитать нечем. None — обычный
    исход, а не ошибка: вызывающий тогда пользуется прежним сигналом.
    """
    if not available() or len(tracks) < 2:
        return None
    try:
        frames = _read_frames(clip_path, start, duration, geom.src_w, geom.src_h)
        if len(frames) < FPS:
            return None
        feats = _read_mfcc(clip_path, start, duration)
        length = min(len(feats) // MFCC_PER_FRAME, len(frames))
        if length < FPS:
            return None
        feats = feats[:length * MFCC_PER_FRAME]
        frames = frames[:length]

        scale = geom.src_w / float(sample_width)
        boxes = _boxes_at_fps(tracks, length, 4, scale)   # sample_fps = framing.SAMPLE_FPS

        session = _get_session()
        out = np.zeros((len(tracks), length), dtype=np.float32)
        for t in range(len(tracks)):
            crops = _face_crops(frames, boxes, t)
            acc = np.zeros(length, dtype=np.float64)
            for seconds in DURATIONS:
                step = seconds * FPS
                piece = np.zeros(length, dtype=np.float32)
                for lo in range(0, length, step):
                    hi = min(lo + step, length)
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
