"""Детекция веб-камеры стримера в углу кадра.

Модуль отвечает на вопрос: есть ли на стриме наложенная в углу вебка, где она
находится и какова уверенность в детекции.

Работает на тех же серых кадрах и рамках лиц, которые уже посчитал _Framing.
Своего прохода по видео модуль не делает: чистый numpy за доли секунды.
"""
from collections import namedtuple
import numpy as np
import framing

Webcam = namedtuple("Webcam", "box corner confidence")

# --- Пороги детекции вебки ---------------------------------------------------

# 1. Поведение лица стримера.
# Доля сэмплов с лицом в самом устойчивом треке. На эталоне 0.99 (160 из 161).
# Порог 0.15 учитывает, что стример может периодически опускать голову, пить воду или отворачиваться.
WEBCAM_MIN_FACE_SHARE = 0.15

# Максимальная ширина лица в долях ширины кадра. На эталоне 0.046 (4.6%).
# Крупное лицо (> 12%) — это крупный план на камеру или разговор, а не вебка.
WEBCAM_MAX_FACE_WIDTH = 0.12

# Максимальный разброс центра лица (стандартное отклонение) в долях ширины кадра.
# На эталоне 0.003 (0.3%, ±6 px). Гуляющее лицо — это съёмка на камеру или IRL,
# а не вебка на мониторе/штативе.
WEBCAM_MAX_FACE_JITTER = 0.03

# 2. Границы панели.
# Максимальный отступ панели от угла кадра (3% ширины и высоты кадра).
# Вебка стримера обязана касаться края кадра двумя сторонами (стоять в углу).
WEBCAM_MAX_CORNER_MARGIN = 0.03

# Допустимые размеры панели в долях кадра источника:
# ширина 10–50% ширины кадра (на эталоне 532/1920 = 27.7%),
# высота 10–60% высоты кадра (на эталоне 352/1080 = 32.6%).
WEBCAM_MIN_WIDTH_SHARE = 0.10
WEBCAM_MAX_WIDTH_SHARE = 0.50
WEBCAM_MIN_HEIGHT_SHARE = 0.10
WEBCAM_MAX_HEIGHT_SHARE = 0.60

# Допустимые пропорции панели (width / height): 0.8–2.5.
# На эталоне 1.51 (532x352). Отсеивает узкие полосы интерфейса, чата или баннеров.
WEBCAM_MIN_ASPECT = 0.8
WEBCAM_MAX_ASPECT = 2.5

# Минимальная выраженность границы относительно среднего градиента в области поиска.
WEBCAM_MIN_EDGE_PROMINENCE = 1.15

# Минимальный средний градиент вдоль границы панели (по шкале 0..255).
# На эталоне 13.0 по вертикали и 26.2 по горизонтали.
# Отсеивает гладкие однотонные области без физической границы.
WEBCAM_MIN_EDGE_GRADIENT = 5.0

# 3. Проверка гипотезы движением.
# Отношение среднего движения внутри панели к среднему движению снаружи.
# На эталоне 0.31 (6.5 против 21.2). Внутри вебки стример сидит спокойно,
# а снаружи идёт активный геймплей. Отсеивает статичные плашки интерфейса
# (таблицу счёта, карту), где движение внутри нулевое, но и снаружи может быть тишина.
WEBCAM_MAX_MOTION_RATIO = 0.70


def _even(value):
    """Округление до ближайшего чётного целого для корректного кодирования в x264."""
    return int(round(value / 2.0)) * 2


def find_pane(frames_gray, faces, geom) -> Webcam | None:
    """Найти панель веб-камеры по набору кадров и детекциям лиц.

    Возвращает Webcam(box=(x, y, w, h), corner=..., confidence=...)
    в координатах источника geom.src_w x geom.src_h, или None, если вебка
    не найдена или не прошла ни одну из проверок.
    """
    webcam_obj, _why = find_pane_detailed(frames_gray, faces, geom)
    return webcam_obj


def find_pane_detailed(frames_gray, faces, geom) -> tuple[Webcam | None, str | None]:
    """То же, что find_pane, но со строкой причины отказа вторым элементом кортежа."""
    frames = np.asarray(frames_gray)
    if frames.ndim != 3 or len(frames) < 2:
        return None, "layout: не удалось прочитать кадры для анализа"
    if not faces:
        return None, "layout: лиц в кадре нет — вебку не по чему искать"

    sample_h, sample_w = frames.shape[1:3]
    if sample_w == 0 or sample_h == 0 or not geom.src_w or not geom.src_h:
        return None, "layout: не удалось определить геометрию кадра"

    scale_x = geom.src_w / float(sample_w)
    scale_y = geom.src_h / float(sample_h)

    # --- 1. Лицо ведёт себя как вебка ---
    tracks = framing.track_faces(faces, min_share=WEBCAM_MIN_FACE_SHARE)
    if not tracks:
        return None, "layout: лиц в кадре нет — вебку не по чему искать"

    # Самый устойчивый трек (наибольшее количество кадров с лицом)
    track = max(tracks, key=lambda tr: sum(1 for b in tr.boxes if b is not None))
    seen = [b for b in track.boxes if b is not None]
    face_share = len(seen) / float(len(frames))
    if face_share < WEBCAM_MIN_FACE_SHARE:
        return None, "layout: лиц в кадре нет — вебку не по чему искать"

    face_w_median = float(np.median([b[2] for b in seen]))
    if face_w_median / sample_w > WEBCAM_MAX_FACE_WIDTH:
        w_pct = round(face_w_median * 100.0 / sample_w)
        return None, f"layout: лицо занимает {w_pct}% ширины — это план на камеру, а не вебка"

    xs = [b[0] + b[2] / 2.0 for b in seen]
    ys = [b[1] + b[3] / 2.0 for b in seen]
    if float(np.std(xs)) / sample_w > WEBCAM_MAX_FACE_JITTER:
        return None, "layout: лицо не держится на месте — это не вебка, а съёмка на камеру"

    face_cx = float(np.median(xs))
    face_cy = float(np.median(ys))
    is_left = face_cx < sample_w / 2.0
    is_top = face_cy < sample_h / 2.0

    if is_top and is_left:
        corner = "top-left"
    elif is_top and not is_left:
        corner = "top-right"
    elif not is_top and is_left:
        corner = "bottom-left"
    else:
        corner = "bottom-right"

    face_min_x = min(b[0] for b in seen)
    face_max_x = max(b[0] + b[2] for b in seen)
    face_min_y = min(b[1] for b in seen)
    face_max_y = max(b[1] + b[3] for b in seen)

    # --- 2. Границы панели по градиенту усреднённого кадра ---
    mean_frame = np.mean(frames, axis=0).astype(np.float64)
    # diff вдоль x: размер (H, W - 1)
    gx = np.abs(np.diff(mean_frame, axis=1))
    # diff вдоль y: размер (H - 1, W)
    gy = np.abs(np.diff(mean_frame, axis=0))

    min_w = int(round(sample_w * WEBCAM_MIN_WIDTH_SHARE))
    max_w = int(round(sample_w * WEBCAM_MAX_WIDTH_SHARE))
    min_h = int(round(sample_h * WEBCAM_MIN_HEIGHT_SHARE))
    max_h = int(round(sample_h * WEBCAM_MAX_HEIGHT_SHARE))
    max_margin_x = int(round(sample_w * WEBCAM_MAX_CORNER_MARGIN))
    max_margin_y = int(round(sample_h * WEBCAM_MAX_CORNER_MARGIN))

    # В зависимости от угла кадра формируем области поиска и суммирования градиентов
    if corner == "top-left":
        x0 = 0
        y0 = 0
        cand_x_min = max(int(np.ceil(face_max_x)), min_w)
        cand_x_max = min(sample_w - 1, max_w)
        cand_y_min = max(int(np.ceil(face_max_y)), min_h)
        cand_y_max = min(sample_h - 1, max_h)
        if cand_x_min >= cand_x_max or cand_y_min >= cand_y_max:
            return None, "layout: рамка вебки не нашлась по краям кадра"
        col_energy = np.sum(gx[:cand_y_max, :], axis=0)
        row_energy = np.sum(gy[:, :cand_x_max], axis=1)

        best_score = -1.0
        best_box = None
        for x in range(cand_x_min, cand_x_max + 1):
            for y in range(cand_y_min, cand_y_max + 1):
                w, h = x - x0, y - y0
                if not (WEBCAM_MIN_ASPECT <= w / float(h) <= WEBCAM_MAX_ASPECT):
                    continue
                score = col_energy[x] + row_energy[y]
                if score > best_score:
                    best_score = score
                    best_box = (x0, y0, w, h)

    elif corner == "top-right":
        x1 = sample_w
        y0 = 0
        cand_x_min = max(0, sample_w - max_w)
        cand_x_max = min(int(np.floor(face_min_x)), sample_w - min_w)
        cand_y_min = max(int(np.ceil(face_max_y)), min_h)
        cand_y_max = min(sample_h - 1, max_h)
        if cand_x_min >= cand_x_max or cand_y_min >= cand_y_max:
            return None, "layout: рамка вебки не нашлась по краям кадра"
        col_energy = np.sum(gx[:cand_y_max, :], axis=0)
        row_energy = np.sum(gy[:, cand_x_min:], axis=1)

        best_score = -1.0
        best_box = None
        for x in range(cand_x_min, cand_x_max + 1):
            for y in range(cand_y_min, cand_y_max + 1):
                w, h = x1 - x, y - y0
                if not (WEBCAM_MIN_ASPECT <= w / float(h) <= WEBCAM_MAX_ASPECT):
                    continue
                score = col_energy[x] + row_energy[y]
                if score > best_score:
                    best_score = score
                    best_box = (x, y0, w, h)

    elif corner == "bottom-left":
        x0 = 0
        y1 = sample_h
        cand_x_min = max(int(np.ceil(face_max_x)), min_w)
        cand_x_max = min(sample_w - 1, max_w)
        cand_y_min = max(0, sample_h - max_h)
        cand_y_max = min(int(np.floor(face_min_y)), sample_h - min_h)
        if cand_x_min >= cand_x_max or cand_y_min >= cand_y_max:
            return None, "layout: рамка вебки не нашлась по краям кадра"
        col_energy = np.sum(gx[cand_y_min:, :], axis=0)
        row_energy = np.sum(gy[:, :cand_x_max], axis=1)

        best_score = -1.0
        best_box = None
        for x in range(cand_x_min, cand_x_max + 1):
            for y in range(cand_y_min, cand_y_max + 1):
                w, h = x - x0, y1 - y
                if not (WEBCAM_MIN_ASPECT <= w / float(h) <= WEBCAM_MAX_ASPECT):
                    continue
                score = col_energy[x] + row_energy[y]
                if score > best_score:
                    best_score = score
                    best_box = (x0, y, w, h)

    else:  # bottom-right
        x1 = sample_w
        y1 = sample_h
        cand_x_min = max(0, sample_w - max_w)
        cand_x_max = min(int(np.floor(face_min_x)), sample_w - min_w)
        cand_y_min = max(0, sample_h - max_h)
        cand_y_max = min(int(np.floor(face_min_y)), sample_h - min_h)
        if cand_x_min >= cand_x_max or cand_y_min >= cand_y_max:
            return None, "layout: рамка вебки не нашлась по краям кадра"
        col_energy = np.sum(gx[cand_y_min:, :], axis=0)
        row_energy = np.sum(gy[:, cand_x_min:], axis=1)

        best_score = -1.0
        best_box = None
        for x in range(cand_x_min, cand_x_max + 1):
            for y in range(cand_y_min, cand_y_max + 1):
                w, h = x1 - x, y1 - y
                if not (WEBCAM_MIN_ASPECT <= w / float(h) <= WEBCAM_MAX_ASPECT):
                    continue
                score = col_energy[x] + row_energy[y]
                if score > best_score:
                    best_score = score
                    best_box = (x, y, w, h)

    if not best_box:
        return None, "layout: рамка вебки не нашлась по краям кадра"

    # Проверка выраженности найденной границы
    mean_col = float(np.mean(col_energy[cand_x_min:cand_x_max + 1]))
    mean_row = float(np.mean(row_energy[cand_y_min:cand_y_max + 1]))
    # Край по x (внутренняя граница)
    edge_x = best_box[0] + best_box[2] if is_left else best_box[0]
    edge_y = best_box[1] + best_box[3] if is_top else best_box[1]
    if edge_x >= len(col_energy) or edge_y >= len(row_energy):
        return None, "layout: рамка вебки не нашлась по краям кадра"

    if mean_col > 0 and col_energy[edge_x] < mean_col * WEBCAM_MIN_EDGE_PROMINENCE:
        return None, "layout: рамка вебки не нашлась по краям кадра"
    if mean_row > 0 and row_energy[edge_y] < mean_row * WEBCAM_MIN_EDGE_PROMINENCE:
        return None, "layout: рамка вебки не нашлась по краям кадра"

    # Границы обязаны иметь ощутимый физический контраст
    col_span = float(cand_y_max if is_top else (sample_h - cand_y_min))
    row_span = float(cand_x_max if is_left else (sample_w - cand_x_min))
    if col_span > 0 and col_energy[edge_x] / col_span < WEBCAM_MIN_EDGE_GRADIENT:
        return None, "layout: рамка вебки не нашлась по краям кадра"
    if row_span > 0 and row_energy[edge_y] / row_span < WEBCAM_MIN_EDGE_GRADIENT:
        return None, "layout: рамка вебки не нашлась по краям кадра"

    bx, by, bw, bh = best_box

    # Лицо обязано лежать внутри панели (с учётом погрешности детектора в 5px и обрезки по краю кадра)
    face_min_x_c = max(0.0, face_min_x)
    face_min_y_c = max(0.0, face_min_y)
    face_max_x_c = min(float(sample_w), face_max_x)
    face_max_y_c = min(float(sample_h), face_max_y)
    margin = 5.0
    if not (bx - margin <= face_min_x_c and bx + bw + margin >= face_max_x_c and
            by - margin <= face_min_y_c and by + bh + margin >= face_max_y_c):
        return None, "layout: рамка вебки не нашлась по краям кадра"

    # --- 3. Проверка гипотезы движением ---
    diffs = np.abs(np.diff(frames.astype(np.float64), axis=0))
    motion_in = float(np.mean(diffs[:, by:by + bh, bx:bx + bw]))
    mask = np.ones((sample_h, sample_w), dtype=bool)
    mask[by:by + bh, bx:bx + bw] = False
    motion_out = float(np.mean(diffs[:, mask]))

    if motion_out <= 0:
        return None, "layout: внутри найденной рамки столько же движения, сколько снаружи"
    # Порог отношения проверяем только при активном движении фона.
    # Если игра в статичном меню/лобби (motion_out < 3.5), стример естественно
    # шевелится активнее застывшего экрана, и это не повод отказывать в раскладке.
    if motion_out >= 3.5 and (motion_in / motion_out) > WEBCAM_MAX_MOTION_RATIO:
        return None, "layout: внутри найденной рамки столько же движения, сколько снаружи"

    # Перевод в пиксели источника с чётными размерами
    src_x = _even(bx * scale_x)
    src_y = _even(by * scale_y)
    src_w = _even(bw * scale_x)
    src_h = _even(bh * scale_y)

    return Webcam(
        box=(src_x, src_y, src_w, src_h),
        corner=corner,
        confidence=round(face_share, 2),
    ), None
