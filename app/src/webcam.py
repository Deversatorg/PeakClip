"""Детекция веб-камеры стримера у края кадра.

Модуль отвечает на вопрос: есть ли на стриме наложенная вебка, где она
находится и какова уверенность в детекции.

Работает на тех же серых кадрах и рамках лиц, которые уже посчитал _Framing.
Своего прохода по видео модуль не делает: чистый numpy за доли секунды.
"""
from collections import namedtuple
import logging
import numpy as np
import framing

Webcam = namedtuple("Webcam", "box corner confidence")
PANE_NOT_CONFIRMED = "Не удалось надёжно определить границы вебки на этом клипе"
_LOG = logging.getLogger(__name__)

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

# Безрамочная, круглая или green-screen вебка не имеет двух резких границ.
# Её принимаем только по существенно более строгому набору независимых
# признаков, чтобы не объявить вебкой человека в обычной студийной съёмке.
BORDERLESS_MIN_FACE_SHARE = 0.60
BORDERLESS_MAX_JITTER = 0.02
BORDERLESS_MIN_CONFIDENCE = 0.72

# A video-call grid is a regular UI layout, not merely several stable faces
# with a bright cabinet/LED strip between them. Centres may move within their
# tiles, but they still have to agree with one plausible row/column/grid and
# every expected separator has to exist near the cell boundary.
CONFERENCE_MAX_FACE_SIZE_RATIO = 1.7
CONFERENCE_MIN_TRACK_SHARE = 0.60
CONFERENCE_CELL_OFFSET = 0.32
CONFERENCE_SEPARATOR_TOLERANCE = 0.018


def _even(value):
    """Округление до ближайшего чётного целого для корректного кодирования в x264."""
    return int(round(value / 2.0)) * 2


def verify_webcam_composite(frames, faces, box_sample, corner, geom, tracks=None,
                            bordered=False, outside_faces_are_content=False) -> tuple[bool, str | None]:
    """Проверка гипотезы составного экрана («вебка стримера + отдельный экран/геймплей»).

    Отделяет прямоугольную панель от элементов интерьера, мебели, студийных стен
    и непрерывного фона. Проверяет:
    1. Отсутствие других устойчивых участников вне кандидатской панели,
       кроме случая, когда две постоянные границы доказывают отдельную
       видеопанель (в просматриваемом ролике тоже могут быть лица).
    2. Запас под подбородком (граница панели не должна резать шею/торс,
       когда тело продолжается вниз в «экран»).
    3. Различие в движении (одинаковый низкий комнатный шум внутри и снаружи
       указывает на съёмку комнаты, а не на геймплей с вебкой).
    """
    bx, by, bw, bh = box_sample
    frames = np.asarray(frames)
    sh, sw = frames.shape[1:3]
    if sw == 0 or sh == 0:
        return False, "layout: пустые кадры"

    # 1. Лица вне панели: в стриме с игрой вне вебки нет реальных людей в комнате
    if tracks is None:
        tracks = framing.track_faces(faces, min_share=0.25) if faces else []
    outside_faces = 0
    margin = 4.0
    for tr in tracks:
        seen = [b for b in tr.boxes if b is not None]
        if len(seen) < 0.25 * len(frames):
            continue
        fcx = float(np.median([b[0] + b[2] / 2.0 for b in seen]))
        fcy = float(np.median([b[1] + b[3] / 2.0 for b in seen]))
        f_min_x = float(np.percentile([b[0] for b in seen], 10))
        f_max_x = float(np.percentile([b[0] + b[2] for b in seen], 90))
        f_min_y = float(np.percentile([b[1] for b in seen], 10))
        f_max_y = float(np.percentile([b[1] + b[3] for b in seen], 90))

        is_outside = (fcx < bx or fcx > bx + bw or fcy < by or fcy > by + bh)
        crosses = (f_min_x < bx - margin or f_max_x > bx + bw + margin or
                   (by + bh < sh - 8 and f_max_y > by + bh + margin))
        if is_outside or crosses:
            outside_faces += 1

    if outside_faces > 0 and not outside_faces_are_content:
        return False, f"layout: вне панели найдены другие участники ({outside_faces}); групповая съёмка в комнате, а не вебка"

    # 2. Проверка границы торса/шеи
    # Если панель прикреплена к верхнему краю, её нижняя граница by + bh не должна
    # резать лицо/подбородок, если она не упирается в край кадра.
    if corner.startswith("top-") and by + bh < sh - 8:
        for tr in tracks:
            seen = [b for b in tr.boxes if b is not None]
            if not seen:
                continue
            fcx = float(np.median([b[0] + b[2] / 2.0 for b in seen]))
            fcy = float(np.median([b[1] + b[3] / 2.0 for b in seen]))
            if bx <= fcx <= bx + bw and by <= fcy <= by + bh:
                f_bottom = float(np.percentile([b[1] + b[3] for b in seen], 90))
                f_h = float(np.median([b[3] for b in seen]))
                if by + bh < f_bottom + 0.25 * f_h:
                    return False, "layout: нижняя граница панели режет подбородок/шею человека"

    # 3. Проверка движения: отсечение одинакового комнатного шума
    diffs = np.abs(np.diff(frames.astype(np.float64), axis=0))
    inside = diffs[:, by:by + bh, bx:bx + bw]
    motion_in = float(np.mean(inside))
    mask = np.ones((sh, sw), dtype=bool)
    mask[by:by + bh, bx:bx + bw] = False
    motion_out = float(np.mean(diffs[:, mask]))

    if motion_out > 0.1:
        if not bordered and motion_out >= 3.5 and (motion_in / motion_out) > WEBCAM_MAX_MOTION_RATIO:
            return False, f"layout: отношение движения внутри/снаружи {motion_in / motion_out:.2f} превышает порог {WEBCAM_MAX_MOTION_RATIO:.2f}"
        if (not outside_faces_are_content and motion_in < 3.0 and motion_out < 3.0
                and 0.75 <= (motion_in / motion_out) <= 1.40):
            return False, f"layout: одинаковый фоновый шум внутри и снаружи ({motion_in:.2f} vs {motion_out:.2f}); комнатная съёмка"

    return True, None


def _find_edge_overlay_pane(frames, faces, geom) -> tuple[Webcam | None, str | None]:
    """Panel attached to the top/bottom edge but not to a corner.

    Streamers often center a multi-person camera panel above a shared screen.
    Three independently strong sides plus persistent faces are required; a
    normal full-frame studio shot has neither the edge attachment nor those
    rectangular boundaries.
    """
    frames = np.asarray(frames)
    h, w = frames.shape[1:3]
    tracks = framing.track_faces(faces, min_share=0.35)
    summaries = []
    for track in tracks:
        seen = [box for box in track.boxes if box is not None]
        if not seen:
            continue
        summaries.append({
            "track": track,
            "share": len(seen) / float(len(frames)),
            "cx": float(np.median([b[0] + b[2] / 2.0 for b in seen])),
            "cy": float(np.median([b[1] + b[3] / 2.0 for b in seen])),
            "x0": float(np.percentile([b[0] for b in seen], 10)),
            "x1": float(np.percentile([b[0] + b[2] for b in seen], 90)),
            "y0": float(np.percentile([b[1] for b in seen], 10)),
            "y1": float(np.percentile([b[1] + b[3] for b in seen], 90)),
            "fw": float(np.median([b[2] for b in seen])),
            "jitter": max(
                float(np.std([b[0] + b[2] / 2.0 for b in seen])) / w,
                float(np.std([b[1] + b[3] / 2.0 for b in seen])) / h),
        })

    mean = frames.mean(axis=0).astype(np.float32)
    gx = np.abs(np.diff(mean, axis=1))
    gy = np.abs(np.diff(mean, axis=0))
    margin_x = int(w * WEBCAM_MAX_CORNER_MARGIN)
    candidates = []

    for edge in ("top", "bottom"):
        group = [item for item in summaries
                 if (item["cy"] < h * .36 if edge == "top" else item["cy"] > h * .64)]
        if not group:
            continue
        # Transient alerts and briefly visible remote tiles do not define the
        # template for the entire clip.
        group = [item for item in group
                 if item["share"] >= 0.60 and item["fw"] / w <= .12 and
                 item["jitter"] <= WEBCAM_MAX_FACE_JITTER]
        # A single centred face can be an ordinary camera composition. The
        # edge-panel shortcut is for the multi-person strip used over shared
        # content; single-person borderless overlays use the stricter motion
        # fallback below.
        if len(group) < 2:
            continue
        face_x0 = int(min(item["x0"] for item in group))
        face_x1 = int(max(item["x1"] for item in group))
        face_y0 = int(min(item["y0"] for item in group))
        face_y1 = int(max(item["y1"] for item in group))

        x0_lo, x0_hi = max(margin_x + 1, face_x0 - int(w * .22)), face_x0
        x1_lo, x1_hi = face_x1, min(w - margin_x - 1, face_x1 + int(w * .22))
        if x0_lo >= x0_hi or x1_lo >= x1_hi:
            continue
        if edge == "top":
            y_lo, y_hi = max(face_y1, int(h * .10)), min(h - 1, int(h * .45))
            vertical_slice = slice(0, y_hi)
        else:
            y_lo, y_hi = max(1, int(h * .55)), min(face_y0, int(h * .90))
            vertical_slice = slice(y_lo, h)
        if y_lo >= y_hi:
            continue

        col_energy = gx[vertical_slice].mean(axis=0)
        x0s = sorted(range(x0_lo, x0_hi + 1),
                     key=lambda x: col_energy[min(x, len(col_energy) - 1)],
                     reverse=True)[:10]
        x1s = sorted(range(x1_lo, x1_hi + 1),
                     key=lambda x: col_energy[min(x, len(col_energy) - 1)],
                     reverse=True)[:10]
        row_scope = slice(max(0, x0_lo), min(w, x1_hi))
        row_energy = gy[:, row_scope].mean(axis=1)
        ys = sorted(range(y_lo, y_hi + 1),
                     key=lambda y: row_energy[min(y, len(row_energy) - 1)],
                     reverse=True)[:12]

        for x0 in x0s:
            for x1 in x1s:
                if x1 <= x0:
                    continue
                for boundary_y in ys:
                    y0, y1 = ((0, boundary_y) if edge == "top"
                              else (boundary_y, h))
                    pw, ph = x1 - x0, y1 - y0
                    if not (w * .14 <= pw <= w * .62 and
                            h * .10 <= ph <= h * .45 and
                            WEBCAM_MIN_ASPECT <= pw / float(ph) <= WEBCAM_MAX_ASPECT):
                        continue
                    left_edge = float(gx[y0:y1, max(0, x0 - 1)].mean())
                    right_edge = float(gx[y0:y1, min(gx.shape[1] - 1, x1)].mean())
                    row = min(gy.shape[0] - 1, boundary_y if edge == "top"
                              else max(0, boundary_y - 1))
                    cross_edge = float(gy[row, x0:x1].mean())
                    interior_gy = float(gy[y0:y1, x0:x1].mean())
                    if interior_gy > 0.5 and (cross_edge / interior_gy) < 1.4:
                        continue
                    weakest = min(left_edge, right_edge, cross_edge)
                    if weakest < WEBCAM_MIN_EDGE_GRADIENT:
                        continue
                    if not all(x0 <= item["x0"] - item["fw"] * .55 and
                               x1 >= item["x1"] + item["fw"] * .55 and
                               y0 - 4 <= item["y0"] and y1 + 4 >= item["y1"]
                               for item in group):
                        continue
                    score = weakest + min(left_edge, right_edge) * .25
                    candidates.append((score, x0, y0, pw, ph, group, edge))

    if not candidates:
        return None, None

    valid_candidates = []
    rejection_reasons = []
    for cand in candidates:
        _score, x0, y0, pw, ph, group, edge = cand
        ok, why = verify_webcam_composite(
            frames, faces, (x0, y0, pw, ph), f"{edge}-center", geom, tracks=tracks)
        if ok:
            valid_candidates.append(cand)
        elif why:
            rejection_reasons.append(why)

    if not valid_candidates:
        return None, (rejection_reasons[0] if rejection_reasons else "layout: краевая панель не подтверждена как составной экран")

    _score, x, y, pane_w, pane_h, group, edge = max(valid_candidates, key=lambda item: item[0])
    scale_x, scale_y = geom.src_w / float(w), geom.src_h / float(h)
    confidence = min(item["share"] for item in group)
    return Webcam(
        box=(_even(x * scale_x), _even(y * scale_y),
             _even(pane_w * scale_x), _even(pane_h * scale_y)),
        corner=f"{edge}-center", confidence=round(confidence, 2)), None


def _find_side_pane(frames, faces, geom):
    """Find three persistent panel seams; face motion only seeds the search.

    Unlike borderless inference, this path requires spatially concentrated
    boundaries in most sampled frames. Paused gameplay is allowed. All face
    tracks propose candidates before composite validation selects a winner.
    """
    n, h, w = frames.shape
    tracks = framing.track_faces(faces, min_share=WEBCAM_MIN_FACE_SHARE)
    if not tracks:
        return None, None
    # Bound memory and validation cost independently of clip duration.
    sampled = frames[np.linspace(0, n - 1, min(n, 24), dtype=int)].astype(np.float32)
    gx = np.abs(np.diff(sampled, axis=2))
    gy = np.abs(np.diff(sampled, axis=1))
    candidates = {}
    strongest_persistence = 0.0

    def peaks(values, lo, hi, count=8):
        indices = range(max(1, int(lo)), min(len(values) - 1, int(hi)))
        return sorted(indices, key=lambda i: values[i], reverse=True)[:count]

    def seam(values, boundary):
        # Compare a seam to nearby parallel lines, not global scene contrast.
        band = values[:, max(0, boundary - 4):boundary + 5]
        centre = values[:, boundary]
        baseline = np.median(band, axis=1)
        good = (centre >= WEBCAM_MIN_EDGE_GRADIENT) & (centre >= baseline * 1.35)
        return float(good.mean()), float(np.median(centre / np.maximum(baseline, 1)))

    for track in tracks:
        boxes = np.asarray([b[:4] for b in track.boxes if b is not None])
        x0, y0 = np.percentile(boxes[:, :2], 10, axis=0)
        x1, y1 = np.percentile(boxes[:, :2] + boxes[:, 2:4], 90, axis=0)
        if np.median(boxes[:, 2]) > w * WEBCAM_MAX_FACE_WIDTH:
            continue
        for right in (False, True):
            # Side panes need not touch the top or bottom of the source.
            if (x0 < w * .5 if right else x1 > w * .5):
                continue
            scope = slice(int(y0), max(int(y0) + 1, int(y1)))
            cols = gx[:, scope].mean(axis=(0, 1))
            edges = peaks(cols, w * .5 if right else x1,
                          x0 if right else w * .5)
            for edge in edges:
                bx, ex = (edge + 1, w) if right else (0, edge + 1)
                bw = ex - bx
                if not (w * WEBCAM_MIN_WIDTH_SHARE <= bw <= w * .35):
                    continue
                rows = gy[:, :, bx:ex].mean(axis=(0, 2))
                tops = peaks(rows, max(1, y1 - h * .8), y0)
                bottoms = peaks(rows, y1, min(h - 1, y0 + h * .8))
                for top in tops:
                    for bottom in bottoms:
                        by, bh = top + 1, bottom - top
                        if not (h * .1 <= bh <= h * .8 and .65 <= bw / bh <= 2.5):
                            continue
                        horizontal = gy[:, :, bx:ex].mean(axis=2)
                        vertical = gx[:, by:by + bh].mean(axis=1)
                        seams = [seam(horizontal, top), seam(horizontal, bottom), seam(vertical, edge)]
                        persistence = min(s[0] for s in seams)
                        strongest_persistence = max(strongest_persistence, persistence)
                        if persistence < .65:
                            continue
                        score = min(s[1] for s in seams)
                        key = (bx, by, bw, bh, right)
                        candidates[key] = (score, persistence)

    _LOG.info("Side webcam search tracks=%d candidates=%d max_seam_persistence=%.3f",
              len(tracks), len(candidates), strongest_persistence)
    why = None
    for (bx, by, bw, bh, right), (score, persistence) in sorted(
            candidates.items(),
            key=lambda item: (item[0][2] * item[0][3], item[1][1], item[1][0]),
            reverse=True)[:24]:
        corner = 'right-center' if right else 'left-center'
        inside_widths, outside_widths = [], []
        for track in tracks:
            boxes = [b for b in track.boxes if b is not None]
            if not boxes:
                continue
            cx = float(np.median([b[0] + b[2] / 2 for b in boxes]))
            cy = float(np.median([b[1] + b[3] / 2 for b in boxes]))
            widths = inside_widths if bx <= cx <= bx + bw and by <= cy <= by + bh else outside_widths
            widths.append(float(np.median([b[2] for b in boxes])))
        outside_is_screen = bool(
            inside_widths and outside_widths and
            max(outside_widths) >= 1.5 * max(inside_widths))
        ok, reason = verify_webcam_composite(
            frames, faces, (bx, by, bw, bh), corner, geom, tracks=tracks,
            bordered=True, outside_faces_are_content=outside_is_screen)
        _LOG.info("Side webcam box=%s seam_persistence=%.3f seam_contrast=%.3f accepted=%s reason=%s",
                  (bx, by, bw, bh), persistence, score, ok, reason)
        if not ok:
            why = reason
            continue
        sx, sy = geom.src_w / w, geom.src_h / h
        return Webcam((_even(bx * sx), _even(by * sy), _even(bw * sx), _even(bh * sy)),
                      corner, round(persistence, 2)), None
    return None, why


def _find_bottom_corner_overlay(frames, faces, geom):
    """Find a tall camera strip using its two persistent inner borders.

    A streamer may move vertically inside a fixed camera panel while a watched
    video contains another face. The two seams establish that these are
    separate image regions, so neither head jitter nor the outside face is a
    reason to treat them as two people in the same room.
    """
    frames = np.asarray(frames)
    n, h, w = frames.shape
    tracks = framing.track_faces(faces, min_share=0.60)
    if not tracks or h < 40 or w < 80:
        return None

    sampled = frames[np.linspace(0, n - 1, min(n, 24), dtype=int)].astype(np.float32)
    gx = np.abs(np.diff(sampled, axis=2))
    gy = np.abs(np.diff(sampled, axis=1))
    vertical = np.median(gx[:, int(h * .25):].mean(axis=1), axis=0)
    horizontal = np.median(gy[:, :, int(w * .60):].mean(axis=2), axis=0)
    xs = sorted(range(int(w * .60), int(w * .90)),
                key=lambda x: vertical[x], reverse=True)[:10]
    ys = sorted(range(max(1, int(h * .03)), int(h * .48)),
                key=lambda y: horizontal[y], reverse=True)[:10]

    for track in tracks:
        boxes = np.asarray([box[:4] for box in track.boxes if box is not None])
        if len(boxes) < n * .60 or np.median(boxes[:, 2]) > w * WEBCAM_MAX_FACE_WIDTH:
            continue
        centres = boxes[:, :2] + boxes[:, 2:] / 2.0
        cx, cy = np.median(centres, axis=0)
        if cx < w * .73 or np.std(centres[:, 0]) > w * .02:
            continue

        for x in xs:
            bx = x + 1
            bw = w - bx
            if not (w * .10 <= bw <= w * .35 and bx < cx < w):
                continue
            for y in ys:
                by = y + 1
                bh = h - by
                if not (h * .50 <= bh <= h * .90 and .35 <= bw / bh <= .90
                        and by < cy < h):
                    continue
                v = gx[:, by:, x].mean(axis=1)
                v_near = gx[:, by:, max(0, x - 5):x + 6].mean(axis=1)
                v_base = np.median(v_near, axis=1)
                h_line = gy[:, y, bx:].mean(axis=1)
                h_near = gy[:, max(0, y - 5):y + 6, bx:].mean(axis=2)
                h_base = np.median(h_near, axis=1)
                v_share = float(((v >= 8) & (v >= v_base * 2.5)).mean())
                h_share = float(((h_line >= 8) & (h_line >= h_base * 2.5)).mean())
                if min(v_share, h_share) < .80:
                    continue

                ok, why = verify_webcam_composite(
                    frames, faces, (bx, by, bw, bh), "bottom-right", geom,
                    tracks=tracks, bordered=True, outside_faces_are_content=True)
                if not ok:
                    _LOG.info("Bottom corner webcam rejected: %s", why)
                    continue
                sx, sy = geom.src_w / w, geom.src_h / h
                return Webcam(
                    (_even(bx * sx), _even(by * sy),
                     _even(bw * sx), _even(bh * sy)),
                    "bottom-right", round(min(v_share, h_share), 2))
    return None


def find_pane(frames_gray, faces, geom) -> Webcam | None:
    """Найти панель веб-камеры по набору кадров и детекциям лиц.

    Возвращает Webcam(box=(x, y, w, h), corner=..., confidence=...)
    в координатах источника geom.src_w x geom.src_h, или None, если вебка
    не найдена или не прошла ни одну из проверок.
    """
    webcam_obj, _why = find_pane_detailed(frames_gray, faces, geom)
    return webcam_obj


def find_pane_detailed(frames_gray, faces, geom) -> tuple[Webcam | None, str | None]:
    """Keep diagnostic reasons internal; try remaining face tracks on failure."""
    found, why = _find_pane_candidate(frames_gray, faces, geom)
    if found is not None:
        return found, None
    frames = np.asarray(frames_gray)
    if frames.ndim != 3 or len(frames) < 2 or not frames.shape[1] or not frames.shape[2]:
        return None, why
    tracks = framing.track_faces(faces, min_share=WEBCAM_MIN_FACE_SHARE) if faces else []
    ordered = sorted(tracks, key=lambda tr: sum(b is not None for b in tr.boxes), reverse=True)
    reasons = [why] if why else []
    for track in ordered[1:]:
        found, reason = _find_pane_candidate(frames, faces, geom, track)
        if found is not None:
            return found, None
        if reason and reason not in reasons:
            reasons.append(reason)
    _LOG.info("Webcam candidates rejected: %s", "; ".join(reasons))
    # Consumers retain the technical diagnostics; refusal() supplies UI copy.
    return None, "; ".join(reasons) or PANE_NOT_CONFIRMED


def _find_pane_candidate(frames_gray, faces, geom, selected_track=None) -> tuple[Webcam | None, str | None]:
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

    side_panel, side_why = (_find_side_pane(frames, faces, geom)
                            if selected_track is None else (None, None))
    if side_panel is not None:
        return side_panel, None

    bottom_overlay = (_find_bottom_corner_overlay(frames, faces, geom)
                      if selected_track is None else None)
    if bottom_overlay is not None:
        return bottom_overlay, None

    edge_overlay, edge_why = (_find_edge_overlay_pane(frames, faces, geom)
                              if selected_track is None else (None, None))
    if edge_overlay is not None:
        return edge_overlay, None
    candidate_refusal = edge_why or side_why

    # --- 1. Лицо ведёт себя как вебка ---
    tracks = framing.track_faces(faces, min_share=WEBCAM_MIN_FACE_SHARE)
    if not tracks:
        return None, candidate_refusal or "layout: лиц в кадре нет — вебку не по чему искать"

    # Самый устойчивый трек (наибольшее количество кадров с лицом)
    track = selected_track if selected_track is not None else max(
        tracks, key=lambda tr: sum(1 for b in tr.boxes if b is not None))
    seen = [b for b in track.boxes if b is not None]
    face_share = len(seen) / float(len(frames))
    if face_share < WEBCAM_MIN_FACE_SHARE:
        return None, candidate_refusal or "layout: лиц в кадре нет — вебку не по чему искать"

    face_w_median = float(np.median([b[2] for b in seen]))
    if face_w_median / sample_w > WEBCAM_MAX_FACE_WIDTH:
        w_pct = round(face_w_median * 100.0 / sample_w)
        return None, f"layout: лицо занимает {w_pct}% ширины — это план на камеру, а не вебка"

    xs = [b[0] + b[2] / 2.0 for b in seen]
    ys = [b[1] + b[3] / 2.0 for b in seen]
    if float(np.std(xs)) / sample_w > WEBCAM_MAX_FACE_JITTER:
        return None, candidate_refusal or "layout: лицо не держится на месте — это не вебка, а съёмка на камеру"
    if float(np.std(ys)) / sample_h > WEBCAM_MAX_FACE_JITTER:
        return None, candidate_refusal or "layout: лицо не держится на месте — это не вебка, а съёмка на камеру"

    cx, cy = float(np.median(xs)), float(np.median(ys))
    left = cx < sample_w / 2.0
    top = cy < sample_h / 2.0
    is_left = left
    is_top = top
    edge_x = cx if left else sample_w - cx
    edge_y = cy if top else sample_h - cy
    if edge_x > sample_w * 0.28 or edge_y > sample_h * 0.34:
        return None, candidate_refusal or "layout: лицо слишком далеко от угла кадра"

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
            return _borderless_or_reason(frames, track, geom)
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
            return _borderless_or_reason(frames, track, geom)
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
            return _borderless_or_reason(frames, track, geom)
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
            return _borderless_or_reason(frames, track, geom)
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
        return _borderless_or_reason(frames, track, geom)

    # Проверка выраженности найденной границы
    mean_col = float(np.mean(col_energy[cand_x_min:cand_x_max + 1]))
    mean_row = float(np.mean(row_energy[cand_y_min:cand_y_max + 1]))
    # Край по x (внутренняя граница)
    edge_x = best_box[0] + best_box[2] if is_left else best_box[0]
    edge_y = best_box[1] + best_box[3] if is_top else best_box[1]
    if edge_x >= len(col_energy) or edge_y >= len(row_energy):
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)

    if mean_col > 0 and col_energy[edge_x] < mean_col * WEBCAM_MIN_EDGE_PROMINENCE:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)
    if mean_row > 0 and row_energy[edge_y] < mean_row * WEBCAM_MIN_EDGE_PROMINENCE:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)

    # Границы обязаны иметь ощутимый физический контраст
    col_span = float(cand_y_max if is_top else (sample_h - cand_y_min))
    row_span = float(cand_x_max if is_left else (sample_w - cand_x_min))
    if col_span > 0 and col_energy[edge_x] / col_span < WEBCAM_MIN_EDGE_GRADIENT:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)
    if row_span > 0 and row_energy[edge_y] / row_span < WEBCAM_MIN_EDGE_GRADIENT:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)

    bx, by, bw, bh = best_box

    # Лицо обязано лежать внутри панели (с учётом погрешности детектора в 5px и обрезки по краю кадра)
    face_min_x_c = max(0.0, face_min_x)
    face_min_y_c = max(0.0, face_min_y)
    face_max_x_c = min(float(sample_w), face_max_x)
    face_max_y_c = min(float(sample_h), face_max_y)
    margin = 5.0
    if not (bx - margin <= face_min_x_c and bx + bw + margin >= face_max_x_c and
            by - margin <= face_min_y_c and by + bh + margin >= face_max_y_c):
        return None, candidate_refusal or "layout: рамка вебки не нашлась по краям кадра"

    # --- 3. Проверка составного экрана и независимости движения ---
    ok_composite, composite_why = verify_webcam_composite(
        frames, faces, (bx, by, bw, bh), corner, geom, tracks=tracks)
    if not ok_composite:
        return _borderless_or_reason(frames, track, geom, fallback_reason=composite_why or candidate_refusal)

    diffs = np.abs(np.diff(frames.astype(np.float64), axis=0))
    inside = diffs[:, by:by + bh, bx:bx + bw]
    motion_in = float(np.mean(inside))
    mask = np.ones((sample_h, sample_w), dtype=bool)
    mask[by:by + bh, bx:bx + bw] = False
    motion_out = float(np.mean(diffs[:, mask]))

    if motion_out <= 0:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)
    # Порог отношения проверяем только при активном движении фона.
    # Если игра в статичном меню/лобби (motion_out < 3.5), стример естественно
    # шевелится активнее застывшего экрана, и это не повод отказывать в раскладке.
    if motion_out >= 3.5 and (motion_in / motion_out) > WEBCAM_MAX_MOTION_RATIO:
        return _borderless_or_reason(frames, track, geom, fallback_reason=candidate_refusal)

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


def _borderless_or_reason(frames, track, geom, fallback_reason=None):
    found = _find_borderless_pane(frames, track, geom)
    if found:
        return found, None
    return None, fallback_reason or "layout: рамка вебки не нашлась по краям кадра"


def _find_borderless_pane(frames, track, geom):
    """Strict fallback for round, chroma-keyed and otherwise borderless cams."""
    frames = np.asarray(frames)
    sample_h, sample_w = frames.shape[1:3]
    seen = [box for box in track.boxes if box is not None]
    share = len(seen) / max(1.0, float(len(frames)))
    if share < BORDERLESS_MIN_FACE_SHARE:
        return None
    xs = np.asarray([box[0] + box[2] / 2.0 for box in seen])
    ys = np.asarray([box[1] + box[3] / 2.0 for box in seen])
    face_w = float(np.median([box[2] for box in seen]))
    face_h = float(np.median([box[3] for box in seen]))
    if face_w / sample_w > WEBCAM_MAX_FACE_WIDTH:
        return None
    jitter = max(float(np.std(xs)) / sample_w, float(np.std(ys)) / sample_h)
    if jitter > BORDERLESS_MAX_JITTER:
        return None

    cx, cy = float(np.median(xs)), float(np.median(ys))
    left, top = cx < sample_w / 2.0, cy < sample_h / 2.0
    edge_x = cx if left else sample_w - cx
    edge_y = cy if top else sample_h - cy
    if edge_x > sample_w * 0.28 or edge_y > sample_h * 0.34:
        return None
    corner = ("top-" if top else "bottom-") + ("left" if left else "right")

    pane_w = int(min(sample_w * 0.36, max(sample_w * 0.18, face_w * 4.5)))
    pane_h = int(min(sample_h * 0.44, max(sample_h * 0.18, face_h * 3.8)))
    bx = 0 if left else sample_w - pane_w
    by = 0 if top else sample_h - pane_h
    if not (bx <= cx <= bx + pane_w and by <= cy <= by + pane_h):
        return None

    diffs = np.abs(np.diff(frames.astype(np.float32), axis=0))
    inside = diffs[:, by:by + pane_h, bx:bx + pane_w]
    mask = np.ones((sample_h, sample_w), dtype=bool)
    mask[by:by + pane_h, bx:bx + pane_w] = False
    motion_in = float(np.mean(inside))
    motion_out = float(np.mean(diffs[:, mask]))
    if motion_out < 1.0:
        return None
    ratio = motion_in / motion_out
    if ratio > 0.82:
        return None

    persistence_score = min(1.0, (share - BORDERLESS_MIN_FACE_SHARE) / 0.35 + 0.55)
    stability_score = max(0.0, 1.0 - jitter / BORDERLESS_MAX_JITTER)
    independence_score = max(0.0, 1.0 - ratio)
    confidence = (0.50 * persistence_score + 0.30 * stability_score
                  + 0.20 * independence_score)
    if confidence < BORDERLESS_MIN_CONFIDENCE:
        return None

    scale_x = geom.src_w / float(sample_w)
    scale_y = geom.src_h / float(sample_h)

    return Webcam(
        box=(_even(bx * scale_x), _even(by * scale_y),
             _even(pane_w * scale_x), _even(pane_h * scale_y)),
        corner=corner, confidence=round(confidence, 2))


def find_content_roi(frames_gray, geom, include=None):
    """Return only a very confidently bounded complete app/window rectangle.

    Four strong sides are required.
    If that proof is absent, returning None makes the renderer keep the whole
    streamer screen. `include` protects an overlaid webcam from being cropped
    out, so its small duplicate remains visible in the lower zone.
    """
    frames = np.asarray(frames_gray)
    if frames.ndim != 3 or len(frames) < 3:
        return None
    h, w = frames.shape[1:3]
    mean = frames.mean(axis=0).astype(np.float32)
    vx = np.abs(np.diff(mean, axis=1)).mean(axis=0)
    hy = np.abs(np.diff(mean, axis=0)).mean(axis=1)
    vx_mean, hy_mean = float(vx.mean()), float(hy.mean())
    x_candidates = [i for i in range(int(w * .04), int(w * .96))
                    if vx[i] >= max(5.0, vx_mean * 2.2)]
    y_candidates = [i for i in range(int(h * .04), int(h * .96))
                    if hy[i] >= max(5.0, hy_mean * 2.2)]
    x_candidates = sorted(x_candidates, key=lambda i: vx[i], reverse=True)[:10]
    y_candidates = sorted(y_candidates, key=lambda i: hy[i], reverse=True)[:10]
    xs, ys = [0, *sorted(x_candidates), w], [0, *sorted(y_candidates), h]

    include_sample = None
    if include:
        sx, sy = w / float(geom.src_w), h / float(geom.src_h)
        ix, iy, iw, ih = include
        include_sample = (ix * sx, iy * sy, (ix + iw) * sx, (iy + ih) * sy)

    best = None
    for x0 in xs:
        for x1 in xs:
            if x1 - x0 < w * .45 or x1 - x0 > w * .96:
                continue
            for y0 in ys:
                for y1 in ys:
                    if y1 - y0 < h * .45 or y1 - y0 > h * .96:
                        continue
                    if include_sample:
                        ix0, iy0, ix1, iy1 = include_sample
                        if x0 > ix0 or y0 > iy0 or x1 < ix1 or y1 < iy1:
                            continue
                    internal = int(x0 > 0) + int(x1 < w) + int(y0 > 0) + int(y1 < h)
                    # Cropping is more damaging than keeping a little empty
                    # desktop. Require all four independently visible window
                    # sides; windows touching a source edge stay full-frame.
                    if internal < 4:
                        continue
                    energies = []
                    if x0 > 0: energies.append(vx[min(x0, len(vx) - 1)] / max(vx_mean, 1e-6))
                    if x1 < w: energies.append(vx[min(x1, len(vx) - 1)] / max(vx_mean, 1e-6))
                    if y0 > 0: energies.append(hy[min(y0, len(hy) - 1)] / max(hy_mean, 1e-6))
                    if y1 < h: energies.append(hy[min(y1, len(hy) - 1)] / max(hy_mean, 1e-6))
                    if not energies or min(energies) < 2.2:
                        continue
                    area = (x1 - x0) * (y1 - y0)
                    score = min(energies) + area / float(w * h)
                    if best is None or score > best[0]:
                        best = (score, x0, y0, x1, y1)
    if best is None:
        return None
    _score, x0, y0, x1, y1 = best
    scale_x, scale_y = geom.src_w / float(w), geom.src_h / float(h)
    return (_even(x0 * scale_x), _even(y0 * scale_y),
            _even((x1 - x0) * scale_x), _even((y1 - y0) * scale_y))


def _conference_layout(centres, width, height):
    """Expected UI separators for one plausible regular tile arrangement."""
    count = len(centres)
    xs = sorted(point[0] for point in centres)
    ys = sorted(point[1] for point in centres)

    # One horizontal row of equal-width tiles.
    if ys[-1] - ys[0] <= height * .12:
        cell = width / float(count)
        expected = [(index + .5) * cell for index in range(count)]
        if all(abs(actual - target) <= cell * CONFERENCE_CELL_OFFSET
               for actual, target in zip(xs, expected)):
            return [("vertical", index * cell) for index in range(1, count)]

    # One vertical column of equal-height tiles.
    if xs[-1] - xs[0] <= width * .12:
        cell = height / float(count)
        expected = [(index + .5) * cell for index in range(count)]
        if all(abs(actual - target) <= cell * CONFERENCE_CELL_OFFSET
               for actual, target in zip(ys, expected)):
            return [("horizontal", index * cell) for index in range(1, count)]

    # Conservative 2x2 / three-of-four layout. More exotic asymmetric call
    # layouts fall back to speaker_focus, which is safer than inventing a grid.
    if count in (3, 4):
        occupied = set()
        for x, y in centres:
            col, row = int(x >= width / 2.0), int(y >= height / 2.0)
            if (col, row) in occupied:
                return None
            occupied.add((col, row))
            target_x = width * (.25 if col == 0 else .75)
            target_y = height * (.25 if row == 0 else .75)
            if (abs(x - target_x) > width * .16 or
                    abs(y - target_y) > height * .16):
                return None
        return [("vertical", width / 2.0),
                ("horizontal", height / 2.0)]
    return None


def _has_grid_separator(mean_frame, orientation, position):
    """A long, persistent separator close to an expected tile boundary."""
    height, width = mean_frame.shape
    if orientation == "vertical":
        gradient = np.abs(np.diff(mean_frame, axis=1))
        axis_size = width
        baseline = max(1e-6, float(np.median(gradient)))
        radius = max(3, int(round(width * CONFERENCE_SEPARATOR_TOLERANCE)))
        lo, hi = max(0, int(position) - radius), min(gradient.shape[1], int(position) + radius + 1)
        if hi <= lo:
            return False
        line = gradient[:, lo:hi].max(axis=1)
    else:
        gradient = np.abs(np.diff(mean_frame, axis=0))
        axis_size = height
        baseline = max(1e-6, float(np.median(gradient)))
        radius = max(3, int(round(height * CONFERENCE_SEPARATOR_TOLERANCE)))
        lo, hi = max(0, int(position) - radius), min(gradient.shape[0], int(position) + radius + 1)
        if hi <= lo:
            return False
        line = gradient[lo:hi, :].max(axis=0)

    threshold = max(4.0, baseline * 2.6)
    # Mean strength alone accepted a shelf or LED behind the people. A real
    # tile boundary remains visible over a substantial part of its full axis.
    return (float(line.mean()) >= threshold and
            float(np.mean(line >= threshold)) >= .42 and axis_size > 0)


def looks_like_conference_grid(frames_gray, tracks):
    """Conservative structural evidence for a Discord/Meet-style tile grid."""
    if not 2 <= len(tracks) <= 4:
        return False
    frames = np.asarray(frames_gray)
    if frames.ndim != 3 or len(frames) < 3:
        return False
    h, w = frames.shape[1:3]
    centres, widths = [], []
    for track in tracks:
        seen = [box for box in track.boxes if box is not None]
        if len(seen) / float(len(frames)) < CONFERENCE_MIN_TRACK_SHARE:
            return False
        cx = np.asarray([box[0] + box[2] / 2.0 for box in seen])
        cy = np.asarray([box[1] + box[3] / 2.0 for box in seen])
        if np.std(cx) / w > .04 or np.std(cy) / h > .04:
            return False
        centres.append((float(np.median(cx)), float(np.median(cy))))
        widths.append(float(np.median([box[2] for box in seen])))
    if (max(widths) / max(1e-6, min(widths)) > CONFERENCE_MAX_FACE_SIZE_RATIO or
            max(widths) / w > .20):
        return False

    mean = frames.mean(axis=0).astype(np.float32)
    separators = _conference_layout(centres, w, h)
    return bool(separators and all(
        _has_grid_separator(mean, orientation, position)
        for orientation, position in separators))
