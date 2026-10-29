"""Где в кадре происходит важное — чистый анализ, без единой команды ffmpeg.

Модуль отвечает на один вопрос: если из широкого кадра вырезать вертикальное
окно, куда его поставить. Ответ нужен и неподвижной рамке (ступень 1b), и
едущей (ступень 2a), поэтому сигнал у них общий, а различается только то, что
с ним делают дальше.

Здесь нет ни сборки фильтров, ни путей к файлам — всё, кроме sample_frames,
принимает и возвращает числа. Поэтому тесты обходятся синтетическими
массивами: белый квадрат, едущий слева направо, проверяет карту движения
честнее, чем любой реальный клип, потому что правильный ответ известен
заранее. Рендером занимается vertical.py, он импортирует этот модуль.

Новых зависимостей нет: numpy уже стоит ради анализатора чата.
"""
import os
import subprocess
import progress
from collections import namedtuple

import numpy as np

from config import BIN_DIR, FFMPEG

# --- Сэмплирование ------------------------------------------------------------
# 4 кадра в секунду и 480 px по ширине: рамка не может ехать быстрее, чем за
# ней успевает глаз, а мелкая деталь для выбора её положения не нужна. На
# 45-секундном клипе это ~180 сэмплов вместо 2700 кадров.
SAMPLE_FPS = 4
SAMPLE_WIDTH = 480

# --- Карта важности -----------------------------------------------------------
# Движение весит больше заметности: на стриме взгляд ведёт то, что шевелится,
# а не то, что контрастнее. Значения стартовые, калибруются на эталоне.
MOTION_WEIGHT = 1.0
SALIENCY_WEIGHT = 0.6

# Сглаживание карты по горизонтали, в долях ширины сэмпла. Без него в карте
# остаются одиночные столбцы-выбросы, и рамка цепляется за шум.
SMOOTH_FRACTION = 0.05

# Радиус усреднения логарифма спектра, в долях ширины кадра. Классический
# спектральный остаток берёт ядро 3x3 на кадре 64x64, то есть около 5% ширины —
# то есть радиус обязан масштабироваться вместе с кадром, а не быть числом.
# Измерено: с фиксированным радиусом 1 отклик на кадре 160x90 вставал на 20 px
# мимо объекта и профиль выходил периодическим; при радиусе от 2% ширины
# отклик садится на объект и на 160x90, и на боевых 480x270.
SPECTRAL_RADIUS_FRACTION = 0.02

# Зеркальное дополнение кадра по горизонтали перед БПФ, в долях ширины.
#
# БПФ считает картинку периодической, то есть стыкует правый край с левым. На
# реальном кадре это разрыв, и он читается как мощная граница: измерено на
# эталоне — заметность на крайних столбцах была 0.96 и 1.00 при 0.06..0.11 во
# всей середине кадра. Рамку от этого прижимало к краю, и на клипе с вебкой в
# ЛЕВОМ углу ступень 1b уверенно выбирала правый край.
#
# Отражение делает края непрерывными. С дополнением в 25% всплески падают до
# 0.17 и 0.31, дальнейшее увеличение (проверял 50%) не меняет ничего, а стоит
# ещё столько же. Оконная функция вместо этого не подходит: она давит и
# настоящий сигнал по краям, а вебка чаще всего именно в углу.
SPECTRAL_PAD_FRACTION = 0.25

# --- Ступень 2b: вес лиц ------------------------------------------------------
# Лицо не заменяет карту важности, а добавляется к ней бонусом. Замена сделала
# бы рамку слепой к действию: в геймплее лицо стримера маленькое и неподвижное,
# и рамка, ведомая только им, перестала бы показывать то, из-за чего клип
# вообще нарезали.
#
# Вес выглядит большим не случайно. Ступень 1b максимизирует СУММУ важности
# внутри окна шириной ~152 столбца, а лицо даёт узкий высокий пик: широкая
# энергия рекламных баннеров даёт больший интеграл, чем острый бугор лица,
# даже если бугор вдвое выше. Поэтому вес считается против интеграла, а не
# против высоты.
#
# Замерено на эталоне (x ступени 1b, верный ответ для game_webcam_left — окно,
# содержащее лицо на x≈296):
#
#   вес 1.4   x=1312  рамка на баннерах у правого края, регресс
#   вес 4.0   x=1296  там же
#   вес 8.0   x=0     окно 0..608, лицо в кадре
#
# При этом на трёх остальных клипах эталона ответ не меняется. Именно баннеры
# и сломали 1b/2a до появления лиц: они анимированы и притягивают карту
# движения сильнее, чем что-либо ещё в кадре.
FACE_WEIGHT = 8.0

# Ширина гауссова пятна вокруг лица, в долях ширины лица. Точка вместо пятна
# заставила бы рамку ловить лицо ровно по центру окна; человеку же нужно, чтобы
# в кадр попали и плечи, и то, на что человек смотрит.
FACE_SPREAD = 4.0

# Порог уверенности детектора. Ниже 0.6 YuNet начинает находить лица в текстурах
# геймплея — проверено на эталоне.
FACE_SCORE = 0.6

# --- Склейки ------------------------------------------------------------------
# L1-расстояние между нормированными гистограммами яркости соседних сэмплов.
# Выше порога — смена сцены: рамке разрешено прыгнуть, а не ехать через неё.
#
# Порог не абсолютный, а относительный, и это принципиально. С константой 0.35
# из плана детектор находил 17-43 «склейки» на 40-90 сэмплов реальных клипов:
# в шутере быстрый поворот камеры двигает гистограмму не слабее монтажного
# стыка. Сегментация на куски по два сэмпла разрешила бы рамке прыгать почти
# на каждом шаге — ровно то дёрганье, ради борьбы с которым сегментация и
# заводится. Плавное затемнение ловилось по той же причине.
#
# Склейка — это ВЫБРОС на фоне того, что для этого клипа обычно: в спокойной
# сцене выделяется сам стык, в динамичной планка поднимается вместе с фоном.
# Абсолютный минимум нужен отдельно, иначе на статичном клипе, где медиана
# около нуля, склейкой станет любой шум.
SHOT_MIN_DISTANCE = 0.25
SHOT_SPIKE_RATIO = 3.0

# Минимальная длина сегмента в сэмплах: 6 при 4 fps — полторы секунды.
#
# Точность детектора на геймплее вытянуть не удалось. Восемь стыков с самыми
# большими расстояниями были размечены глазами по кадрам до/после: шесть
# оказались настоящими резкими сменами (вспышка, прицел, меню закупки, экран
# смерти), два — почти одинаковыми кадрами, где расстояние раздула тёмная
# сцена. Пробовал расстояние по накопленным гистограммам (Крамера), устойчивое
# к сдвигу яркости: настоящие 0.141..0.523 против ложных 0.374..0.418 — то же
# перекрытие, что и у обычного L1. Смысла в лишней сложности нет.
#
# Поэтому защищаемся не точностью, а последствиями: минимальная длина сегмента
# прямо ограничивает то, что нас волнует — как часто рамке вообще разрешено
# прыгать. Остальное берёт на себя штраф за скорость в solve_path.
SHOT_MIN_SAMPLES = 6


def sample_frames(path, fps=SAMPLE_FPS, width=SAMPLE_WIDTH, height=None,
                  start=None, duration=None, colour=False):
    """Кадры клипа: (n, h, w) серые или (n, h, w, 3) BGR при colour=True.

    Через сырой поток ffmpeg, без opencv. `start`/`duration` вырезают окно
    клипа из длинного буфера — анализ обязан смотреть ровно на те секунды,
    которые попадут в клип, иначе рамка встанет по чужому материалу.

    Ключ -ss стоит ДО -i: это же требование действует в cutter.py и
    vertical.py, и по той же причине — так ffmpeg сдвигает таймлайн к нулю
    перед фильтрами, и номер сэмпла честно соответствует секунде клипа.
    """
    if height is None:
        raise ValueError("sample_frames needs the sampled height "
                         "(compute it from the source geometry)")
    cmd = [FFMPEG, "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    pixel_format = "bgr24" if colour else "gray"
    cmd += ["-vf", f"fps={fps},scale={width}:{height}",
            "-pix_fmt", pixel_format, "-f", "rawvideo", "-"]

    raw = progress.run_cancellable(cmd, capture_output=True, timeout=600).stdout
    channels = 3 if colour else 1
    frame_bytes = width * height * channels
    shape = (height, width, 3) if colour else (height, width)
    n = len(raw) // frame_bytes
    if n == 0:
        return np.empty((0, *shape), np.uint8)
    return np.frombuffer(raw[:n * frame_bytes], np.uint8).reshape(n, *shape)


def to_gray(frames):
    """Серые кадры из цветных. Кадры уже серые — возвращаются как есть.

    Коэффициенты BT.601 и порядок BGR: именно в нём ffmpeg отдаёт bgr24, и
    перепутанный порядок здесь не упал бы, а тихо сместил яркость.
    """
    frames = np.asarray(frames)
    if frames.ndim == 3:
        return frames
    weights = np.array([0.114, 0.587, 0.299])          # B, G, R
    return (frames @ weights).astype(np.uint8)


def sample_height(src_w, src_h, width=SAMPLE_WIDTH):
    """Высота сэмпла, сохраняющая пропорции источника, всегда чётная.

    Считается здесь, а не отдаётся ffmpeg через -2, потому что читателю сырого
    потока размер кадра нужно знать заранее — иначе нечем решейпить.
    """
    if not src_w:
        return 2
    return max(2, 2 * round(width * src_h / src_w / 2))


def _box_smooth_2d(values, radius):
    """Скользящее среднее по двум последним осям.

    Фильтр разделим, поэтому это два прохода одномерного, а не двумерная
    свёртка. Двумерность здесь обязательна: спектральный остаток определён
    как логарифм амплитуды минус его локальное СРЕДНЕЕ ПО СПЕКТРУ, а спектр
    двумерный. Со сглаживанием только по горизонтали максимум заметности
    уезжал: пятно, стоящее на x=110..130, давало argmax на 150.
    """
    smoothed = _box_smooth(values, radius)
    return _box_smooth(smoothed.swapaxes(-1, -2), radius).swapaxes(-1, -2)


def _box_smooth(values, radius):
    """Скользящее среднее по последней оси, края повторяются.

    Своя реализация вместо scipy.uniform_filter: scipy в проекте нет, а нужна
    отсюда ровно одна функция. Через накопленную сумму, то есть за один проход
    независимо от радиуса.
    """
    if radius < 1:
        return np.asarray(values, dtype=np.float64) if values.dtype != np.float32             else values
    # Тип входа сохраняется: у заметности он float32 ради скорости, у карт
    # важности float64. Приведение к float64 здесь удваивало бы память ровно
    # там, где расчёт в неё и упирается.
    v = np.asarray(values, dtype=values.dtype if values.dtype == np.float32
                   else np.float64)
    pad = np.pad(v, [(0, 0)] * (v.ndim - 1) + [(radius, radius)], mode="edge")
    cumulative = np.cumsum(pad, axis=-1)
    cumulative = np.concatenate(
        [np.zeros(cumulative.shape[:-1] + (1,)), cumulative], axis=-1)
    width = 2 * radius + 1
    return (cumulative[..., width:] - cumulative[..., :-width]) / width


def motion_map(frames):
    """Активность по столбцам: (n-1, w) float.

    Модуль разности соседних кадров, просуммированный по строкам. Столбец,
    в котором ничего не меняется, даёт ноль независимо от того, насколько он
    яркий, — именно этим движение отличается от заметности.
    """
    frames = np.asarray(frames)
    if len(frames) < 2:
        return np.zeros((0, frames.shape[-1] if frames.ndim == 3 else 0))
    diff = np.abs(frames[1:].astype(np.int16) - frames[:-1].astype(np.int16))
    return diff.sum(axis=1).astype(np.float64)


def saliency_map(frames):
    """Заметность по столбцам: (n, w) float.

    Спектральный остаток (Hou & Zhang, 2007): логарифм амплитудного спектра
    минус его сглаженная версия. То, что осталось, — отклонения от «обычного»
    для этой картинки, то есть выделяющиеся места. Модель не нужна, всё
    считается одним БПФ на кадр.
    """
    # float32, а не float64: заметность — эвристика, семи значащих цифр ей с
    # запасом, а расчёт упирается не в одну медленную стадию, а в память.
    # Замерено на 100 кадрах 720x270 (после дополнения, 156 МБ во float64):
    # прямое БПФ 2.3с, log/angle 2.2с, сглаживание 2.6с, обратное 3.9с — то
    # есть равномерно по всем стадиям. Половинный тип уполовинивает каждую.
    frames = np.asarray(frames, dtype=np.float32)
    if frames.size == 0:
        return np.zeros((0, frames.shape[-1] if frames.ndim == 3 else 0))

    width = frames.shape[-1]
    pad = int(round(width * SPECTRAL_PAD_FRACTION))
    if pad:
        frames = np.pad(frames, [(0, 0)] * (frames.ndim - 2) + [(0, 0), (pad, pad)],
                        mode="reflect")

    spectrum = np.fft.fft2(frames, axes=(-2, -1))
    log_amplitude = np.log(np.abs(spectrum) + 1e-8, dtype=np.float32)
    radius = max(1, round(frames.shape[-1] * SPECTRAL_RADIUS_FRACTION))
    residual = log_amplitude - _box_smooth_2d(log_amplitude, radius)

    # Фаза не считается отдельно, потому что она уже есть в спектре:
    #
    #   exp(residual + i·φ) = e^residual · e^(i·φ) = spectrum · e^(residual − log|spectrum|)
    #
    # Слева — две тяжёлые стадии на кадр (np.angle по всему спектру и
    # возведение комплексной экспоненты), справа — одно вещественное
    # экспоненцирование и умножение.
    #
    # Это тождество, а не приближение, и проверено как тождество: на 140
    # сэмплах 480×270 медиана 4.62 с против 3.28 с (1.41x, четыре пары
    # прогонов вперемежку после прогрева), максимальное относительное
    # расхождение карт 7e-08 — это шум float32, — и решения кадровки на всех
    # семи клипах эталона совпали до пикселя: положение неподвижной рамки,
    # уверенность, склейки, вся траектория и разбор говорящих.
    #
    # Деление скрыто в вычитании логарифмов, и там же лежит единственная
    # тонкость: log|spectrum| считался с добавкой 1e-8, поэтому на нулевых
    # гармониках множитель конечен, а не бесконечен — spectrum там тоже ноль,
    # и произведение остаётся нулём вместо NaN.
    saliency = np.abs(np.fft.ifft2(spectrum * np.exp(residual - log_amplitude),
                                   axes=(-2, -1))) ** 2
    saliency = saliency.sum(axis=-2)
    return saliency[..., pad:pad + width] if pad else saliency


def importance_map(frames, motion_weight=MOTION_WEIGHT,
                   saliency_weight=SALIENCY_WEIGHT,
                   smooth_fraction=SMOOTH_FRACTION,
                   faces=None, face_weight=FACE_WEIGHT):
    """Куда смотреть, по столбцам: (n, w), нормировано на максимум.

    Движение короче кадров на единицу (это разности), поэтому первый сэмпл
    получает копию второго — иначе индексы карты перестают соответствовать
    сэмплам, а вся дальнейшая арифметика по времени завязана на это равенство.
    """
    frames = to_gray(np.asarray(frames))
    if len(frames) == 0:
        return np.zeros((0, 0))

    motion = motion_map(frames)
    if len(motion):
        motion = np.vstack([motion[:1], motion])
    else:
        motion = np.zeros((len(frames), frames.shape[-1]))
    saliency = saliency_map(frames)

    combined = motion_weight * _normalise(motion) + saliency_weight * _normalise(saliency)

    # Лица — слагаемое, а не множитель и не замена. Умножение обнулило бы всё,
    # где лица нет, и на геймплее без вебки рамке стало бы не за что цепляться;
    # замена ослепила бы её к действию.
    if faces:
        bonus = face_map(faces, frames.shape[-1])
        if len(bonus) == len(combined):
            combined = combined + face_weight * bonus

    radius = int(round(frames.shape[-1] * smooth_fraction))
    return _normalise(_box_smooth(combined, radius))


def _normalise(values):
    """Приводит карту к [0, 1] по глобальному максимуму.

    Именно по глобальному, а не по каждому кадру: покадровая нормировка
    вытянула бы шум в неподвижных сэмплах до той же высоты, что и настоящее
    движение в активных, и рамка задёргалась бы на пустом месте.
    """
    values = np.asarray(values, dtype=np.float64)
    peak = values.max() if values.size else 0.0
    return values / peak if peak > 0 else np.zeros_like(values)


def shot_distances(frames, bins=32):
    """L1-расстояние между гистограммами яркости соседних сэмплов: (n-1,)."""
    frames = np.asarray(frames)
    if len(frames) < 2:
        return np.zeros(0)
    hist = np.stack([np.bincount(f.ravel() >> 3, minlength=bins)[:bins] for f in frames])
    hist = hist / np.maximum(hist.sum(axis=1, keepdims=True), 1)
    return np.abs(np.diff(hist, axis=0)).sum(axis=1)


def detect_shots(frames, min_distance=SHOT_MIN_DISTANCE, spike_ratio=SHOT_SPIKE_RATIO,
                 min_samples=SHOT_MIN_SAMPLES):
    """Границы сцен как список (i_start, i_end) по индексам сэмплов.

    Нужно это ровно для одного правила: через склейку рамка обязана прыгнуть,
    а не проехать. Панорамирование сквозь монтажный стык — характерный
    артефакт наивных реализаций, по нему их и видно.

    Склейкой считается расстояние, которое одновременно велико само по себе и
    выделяется на фоне остальных расстояний этого клипа (см. SHOT_SPIKE_RATIO).
    Отдельная библиотека для этого не нужна.
    """
    frames = np.asarray(frames)
    if len(frames) == 0:
        return []
    if len(frames) == 1:
        return [(0, 1)]

    distance = shot_distances(frames)
    typical = float(np.median(distance))
    threshold = max(min_distance, spike_ratio * typical)

    bounds = [0]
    for i, d in enumerate(distance):
        cut = i + 1
        # Слишком близкая к предыдущей граница отбрасывается, а не сдвигается:
        # сдвиг поставил бы её туда, где ничего не менялось.
        if d > threshold and cut - bounds[-1] >= min_samples                 and len(frames) - cut >= min_samples:
            bounds.append(cut)
    bounds.append(len(frames))
    return [(a, b) for a, b in zip(bounds, bounds[1:]) if b > a]


# --- Ступень 1b: неподвижная умная рамка --------------------------------------
# Отношение максимума сглаженной гистограммы важности к её среднему. Ниже —
# карта плоская, ставить рамку некуда, и честнее откатиться на блюр, чем
# выбирать положение по шуму.
STATIC_MIN_CONFIDENCE = 1.3

# --- Ступень 2a: едущая рамка -------------------------------------------------
# Сетка положений для динамического программирования. 51 — компромисс из
# спеки: шаг около 26 px на кадре 1920, мельче глаз всё равно не различает,
# а стоимость растёт квадратично.
PATH_POSITIONS = 51

# Штраф за смещение рамки, в единицах упущенной важности. Квадратичный, и это
# не украшение: у линейного штрафа переезд на одно и то же расстояние стоит
# одинаково, сделан он одним прыжком или десятью шагами, поэтому оптимум
# телепортируется. Измерено на синтетике — важное перескочило через кадр:
#
#   |Δx|   λ=0.0012   максимальный шаг 1260 px  (прыжок за один сэмпл)
#   (Δx)²  λ=3e-6     максимальный шаг  446 px
#   (Δx)²  λ=1e-5     максимальный шаг  315 px
#   (Δx)²  λ=3e-5     максимальный шаг  184 px  (переезд за шесть сэмплов)
#
# Квадрат делает то же расстояние за k шагов в k раз дешевле, и оптимум сам
# растягивает переезд. Состояние при этом остаётся прежним — только позиция,
# без скорости, — то есть стоимость решения не меняется.
#
# При 4 fps шаг 184 px это 736 px/с, около 38% ширины кадра в секунду: быстрая
# панорама, но не рывок. Калибруется на эталоне.
SPEED_PENALTY = 3e-5
SPEED_POWER = 2


def column_profile(importance):
    """Суммарная важность по столбцам за весь клип: (w,)."""
    importance = np.asarray(importance, dtype=np.float64)
    if importance.size == 0:
        return np.zeros(0)
    return importance.sum(axis=0)


def _window_sums(profile, window):
    """Сумма важности внутри окна ширины `window` для каждого положения левого
    края: (w - window + 1,). Одна свёртка через накопленную сумму."""
    profile = np.asarray(profile, dtype=np.float64)
    window = max(1, min(int(window), len(profile)))
    cumulative = np.concatenate([[0.0], np.cumsum(profile)])
    return cumulative[window:] - cumulative[:-window]


def _window_columns(crop_w, src_w, sample_w):
    """Ширина окна кропа, пересчитанная из пикселей источника в столбцы сэмпла."""
    if not src_w or not sample_w:
        return 1
    return max(1, int(round(crop_w * sample_w / src_w)))


def best_static_x(importance, crop_w, src_w, avoid=None, avoid_share=0.25,
                  center_prior=None, center_std=None):
    """Ступень 1b: куда поставить неподвижную рамку. Возвращает (x, уверенность).

    Гистограмма важности за весь клип сворачивается скользящей суммой по ширине
    окна — то есть выбирается положение, захватывающее максимум суммарной
    важности. Уверенность отвечает на другой вопрос: а есть ли вообще что
    выбирать. Плоская карта даёт отношение около единицы, и тогда любое
    положение не лучше другого.

    `avoid` — область (x, y, w, h) или (x, w) в пикселях источника, окна с перекрытием
    которой более доли `avoid_share` исключаются из поиска. Если подходящих окон
    не остаётся, берётся глобальный оптимум.

    `center_prior` — предпочтительная координата x (например, центр экрана геймплея).
    Если задана, оценка окон взвешивается гауссовым распределением вокруг неё,
    что предотвращает уход рамки на мерцающие рекламные баннеры по краям экрана.
    """
    importance = np.asarray(importance, dtype=np.float64)
    if importance.size == 0:
        return 0, 0.0

    profile = column_profile(importance)
    sample_w = importance.shape[-1]
    sums = _window_sums(profile, _window_columns(crop_w, src_w, sample_w))

    std_dev = center_std if center_std is not None else (crop_w * 0.20)

    def _score(col_idx):
        score = sums[col_idx]
        if center_prior is not None:
            cand_x = col_idx * src_w / float(sample_w)
            weight = float(np.exp(-0.5 * ((cand_x - center_prior) / std_dev) ** 2))
            score *= weight
        return score

    if avoid is not None:
        if hasattr(avoid, "box"):
            avoid = avoid.box
        ax = avoid[0]
        aw = avoid[2] if len(avoid) >= 3 else avoid[1]
        avoid_x1 = ax + aw

        candidates = []
        for left_col in range(len(sums)):
            x = left_col * src_w / float(sample_w)
            overlap = max(0.0, min(x + crop_w, avoid_x1) - max(x, ax))
            if overlap <= avoid_share * crop_w:
                candidates.append(left_col)

        if candidates:
            left_column = max(candidates, key=_score)
        else:
            left_column = max(range(len(sums)), key=_score)
    else:
        left_column = max(range(len(sums)), key=_score)

    x = int(round(left_column * src_w / sample_w))
    mean = float(profile.mean())
    confidence = float(profile.max() / mean) if mean > 0 else 0.0
    return x, confidence


def solve_path(importance, shots, crop_w, src_w, *, positions=PATH_POSITIONS,
               speed_penalty=SPEED_PENALTY, speed_power=SPEED_POWER):
    """Ступень 2a: траектория рамки как список (индекс сэмпла, x).

    Динамическое программирование внутри каждого сегмента отдельно. Мы
    обрабатываем файл, а не поток, поэтому знаем будущее и считаем всю
    траекторию сразу — онлайн-фильтр здесь не нужен и только добавил бы
    запаздывание.

    Цена пути — упущенная важность плюс штраф за смещение. Из этих двух
    слагаемых и получается поведение оператора: стоим, когда интересное стоит,
    плавно едем, когда оно поехало, и снова стоим.

    Сегменты НЕ связываются между собой: на склейке рамка обязана прыгнуть
    мгновенно. Панорамирование через монтажный стык — тот самый артефакт, по
    которому наивную реализацию видно сразу.
    """
    importance = np.asarray(importance, dtype=np.float64)
    n = len(importance)
    if n == 0:
        return []

    sample_w = importance.shape[-1]
    x_max = max(0, src_w - crop_w)
    grid = np.linspace(0, x_max, positions)
    window = _window_columns(crop_w, src_w, sample_w)

    # Выгода каждого положения на каждом сэмпле: сумма важности в окне.
    # Считается один раз для всего клипа, сегменты потом берут свои строки.
    sums = np.stack([_window_sums(row, window) for row in importance])
    left_columns = np.clip(
        np.round(grid * sample_w / src_w).astype(int), 0, sums.shape[1] - 1)
    benefit = sums[:, left_columns]
    peak = benefit.max()
    if peak > 0:
        benefit = benefit / peak

    # Матрица переходов не зависит от сэмпла — считается один раз.
    step_cost = speed_penalty * np.abs(grid[:, None] - grid[None, :]) ** speed_power

    if not shots:
        shots = [(0, n)]

    path = []
    for start, end in shots:
        segment = benefit[start:end]
        if not len(segment):
            continue
        cost = -segment[0].copy()
        back = np.zeros((len(segment), positions), dtype=np.int32)
        for i in range(1, len(segment)):
            total = cost[:, None] + step_cost      # (откуда, куда)
            back[i] = np.argmin(total, axis=0)
            cost = total[back[i], np.arange(positions)] - segment[i]

        k = int(np.argmin(cost))
        chosen = [k]
        for i in range(len(segment) - 1, 0, -1):
            k = int(back[i][k])
            chosen.append(k)
        chosen.reverse()
        path.extend((start + i, int(round(grid[k]))) for i, k in enumerate(chosen))

    return path


def trajectory_spread(path):
    """Размах траектории p95 − p5, в пикселях источника.

    Уверенность ступени 2a. Если рамка почти не двигается, двигать её
    незачем — дешевле и надёжнее отдать управление неподвижной 1b.
    """
    if not path:
        return 0.0
    xs = np.array([x for _, x in path], dtype=np.float64)
    return float(np.percentile(xs, 95) - np.percentile(xs, 5))


_MODEL_NAME = "face_detection_yunet_2023mar.onnx"
_detector_cache = {}


def face_model_path():
    """Путь к модели YuNet или None, если её не положили."""
    path = os.path.join(BIN_DIR, "models", _MODEL_NAME)
    return path if os.path.exists(path) else None


def faces_status():
    """Какая из двух половин детекции на месте: {"opencv": bool, "model": bool}.

    Половины ставятся по-разному — opencv приходит с образом, модель лежит
    файлом рядом, — и совет «пересоберите образ» человеку с собранным образом
    и без модели не помогает. Форма разбирает эти случаи по отдельности.
    """
    try:
        import cv2  # noqa: F401
        has_cv = True
    except Exception:
        has_cv = False
    return {"opencv": has_cv, "model": face_model_path() is not None}


def faces_available():
    """True, если детекция лиц вообще возможна: есть и opencv, и модель.

    Тот же приём, что у speech.is_available(): модуль обязан работать без
    необязательной зависимости, а не падать. Без лиц ступень 2b просто
    вырождается в 2a, и это видно в отчёте, а не происходит молча.
    """
    if face_model_path() is None:
        return False
    try:
        import cv2  # noqa: F401
        return True
    except Exception:
        return False


def _get_detector(width, height, score=FACE_SCORE):
    """Детектор создаётся один раз на размер кадра и переиспользуется.

    Создание печатает предупреждение opencv в stderr и стоит заметного времени,
    а размеров у нас всего один на клип.
    """
    key = (width, height, score)
    if key not in _detector_cache:
        import cv2
        _detector_cache[key] = cv2.FaceDetectorYN.create(
            face_model_path(), "", (width, height), score, 0.3, 5000)
    return _detector_cache[key]


# Детектор запускается на КАЖДОМ сэмпле, и это осознанно — попытка считать
# через кадр (план, пункт A9) отвергнута замером:
#
#   * выигрыш ничтожен. Сама детекция ускоряется ровно вдвое (3.94 → 1.93 с на
#     семи клипах эталона), но это 0.28 с на клип: детектор дёшев, а прежняя
#     оценка «2.1 с на клип» включала одноразовое создание детектора и меряла
#     не то;
#   * цена реальна. Промежуточные кадры приходится ЗАПОЛНЯТЬ предыдущим
#     результатом (пустой список означал бы «лиц нет», а не «не смотрели»), и
#     это меняет карту важности: на game_webcam_left размах траектории
#     обвалился с 1260 до 0 px, то есть каскад выбрал бы другую ступень.
#
# Побочное наблюдение, которое стоит проверить отдельно и уже не ради скорости:
# заполнение промежуточных кадров СТАБИЛИЗИРУЕТ сигнал «кто говорит» — точность
# ступени speakers выросла с 55% до 63% на talk_guests и с 60% до 74% на
# talk_table. Это кандидат в блок B (сглаживание детекций по времени), но
# проверять его нужно на расширенном эталоне: на двух клипах порог
# SPEAKER_MIN_CLARITY уже один раз подгонялся, и второй раз так делать нельзя.
def detect_faces(frames_bgr):
    """Лица на каждом кадре: список списков (x, y, w, h, уверенность).

    Кадры цветные (BGR) — YuNet обучен на цвете. Пустой список для кадра, где
    лиц нет, а не пропуск: индекс кадра обязан соответствовать номеру сэмпла.
    """
    frames_bgr = np.asarray(frames_bgr)
    if frames_bgr.size == 0 or not faces_available():
        return [[] for _ in range(len(frames_bgr))]

    height, width = frames_bgr.shape[1:3]
    detector = _get_detector(width, height)
    found = []
    import progress
    for index, frame in enumerate(frames_bgr):
        # Отмена прогона — между кадрами, а не после всей выборки: на
        # процессоре без видеокарты длинный клип разбирается заметное время.
        if index % 16 == 0 and progress.is_cancelled():
            raise InterruptedError("Cancelled by user")
        _, boxes = detector.detect(np.ascontiguousarray(frame))
        if boxes is None:
            found.append([])
            continue
        found.append([(float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[-1]))
                      for b in boxes])
    return found


def face_map(faces, width, spread=FACE_SPREAD):
    """Бонус за лица по столбцам: (n, width), нормировано на максимум.

    Каждое лицо кладёт гауссово пятно вокруг своего центра. Вес пятна растёт с
    площадью лица: крупный план важнее лица в углу вебки, а два лица рядом
    складываются — именно это и нужно на разговоре с гостями.
    """
    if not faces:
        return np.zeros((0, width))
    columns = np.arange(width, dtype=np.float64)
    out = np.zeros((len(faces), width))
    for i, boxes in enumerate(faces):
        for x, _y, w, h, _score in boxes:
            centre = x + w / 2.0
            sigma = max(1.0, w * spread / 2.0)
            out[i] += (w * h) * np.exp(-((columns - centre) ** 2) / (2 * sigma ** 2))
    return _normalise(out)


# --- Монтаж по говорящему -----------------------------------------------------
# Ступени 1b/2a отвечают на вопрос «где в кадре важное». На разговоре это
# неверная постановка: там важное — КТО СЕЙЧАС ГОВОРИТ, и кадр должен
# переключаться между людьми склейкой, а не искать компромиссное положение
# между ними. Измерено: на клипе с тремя людьми траектория 2a имела два
# различных положения и размах 26 px из 1920 — рамка не переключалась вовсе,
# потому что квадратичный штраф делает переезд дороже любой реплики.

# Насколько далеко должны стоять центры, чтобы считаться разными людьми, в
# ширинах лица. Люди на диване сидят вплотную, и мерить это в столбцах нельзя:
# порог поедет вместе с разрешением и с планом съёмки.
TRACK_SEPARATION_FACES = 1.2

# Насколько далеко лицо может уехать за один сэмпл и остаться тем же человеком,
# в ширинах лица. При 4 fps это четверть секунды: человек успевает сместиться
# на полкорпуса, но не перепрыгнуть через соседа.
TRACK_MAX_STEP_FACES = 1.5

# Сколько сэмплов человека можно не видеть, не теряя его. Детектор промахивается,
# когда человек отворачивается; но если пауза длинная, это уже другой человек.
TRACK_MAX_GAP_SAMPLES = 8

# Доля сэмплов, в которых человека должно быть видно, чтобы считать его
# человеком. Мелькнувшая пару раз рамка — ложное срабатывание детектора.
TRACK_MIN_SHARE = 0.3

# Область рта внутри рамки лица, в долях её размера. Нижняя треть и без краёв:
# там рот и подбородок, а брови и моргание в сигнал попадать не должны.
MOUTH_BAND_Y = (0.60, 1.05)
MOUTH_BAND_X = (0.20, 0.80)

# Ниже этой доли от собственного максимума трека активность считается тишиной.
ACTIVITY_MIN = 0.18

# Претендент обязан лидировать столько сэмплов подряд, прежде чем кадр к нему
# перейдёт: 2 при 4 fps — полсекунды. Короткие вставки («ага», «да-да») кадр
# не рвут.
HOLD_SAMPLES = 2

# И столько сэмплов обязан прожить каждый кадр: 5 при 4 fps — 1.2 секунды.
# Без этого сырой сигнал даёт 19 смен лидера за 79 сэмплов, то есть строб.
DWELL_SAMPLES = 5

# Доля сэмплов, в которых лидер обязан отрываться от второго хотя бы вдвое,
# чтобы сигналу «кто говорит» вообще можно было верить.
#
# Мера появилась после того, как размеченный эталон опроверг ступень: на клипе
# с пятью людьми она давала 50% попаданий против 65% у неподвижной рамки.
# Разбор показал, что виноват сам сигнал — на живом разговоре неречевое
# движение рта (смех, кивки, реакции) перебивает речь: там человек, не
# сказавший ни слова, имел пик 0.68, а говоривший пять реплик из десяти —
# 0.40. Разрешение и потери детектора проверены и отвергнуты: удвоение ширины
# дало 38% против 37%, лица видны 91–100% времени.
#
# Порог 0.6 подобран на ДВУХ размеченных клипах (0.70 против 0.54) и потому
# предварителен: на такой выборке он скорее отделяет эти два клипа, чем общее
# свойство. Уточняется по мере разметки остального эталона.
SPEAKER_MIN_CLARITY = 0.6
SPEAKER_CLARITY_RATIO = 2.0

# Человек ставится не по центру окна: собеседник обычно сбоку, и кадр приятнее,
# когда перед лицом остаётся место. Доля ширины окна, на которую центр смещён
# в сторону остальных людей.
SPEAKER_LEAD = 0.05

# Зона удержания для слежения за говорящим (гистерезис относительно положения камеры):
# SPEAKER_DEADZONE_OUTER (2%): порог начала сопровождения при смещении лица.
# SPEAKER_DEADZONE_INNER (1%): возврат к удержанию кадра, исключает дребезг около порога.
SPEAKER_DEADZONE_OUTER = 0.02
SPEAKER_DEADZONE_INNER = 0.01
SPEAKER_DEADZONE = SPEAKER_DEADZONE_OUTER

Track = namedtuple("Track", "index centre width boxes")


def track_faces(faces, separation=TRACK_SEPARATION_FACES,
                min_share=TRACK_MIN_SHARE, max_step=TRACK_MAX_STEP_FACES,
                max_gap=TRACK_MAX_GAP_SAMPLES):
    """Люди из покадровых рамок лиц: список Track.

    Привязка идёт ОТ КАДРА К КАДРУ, а не кластеризацией положений за весь клип.
    Кластеризация строит не людей, а места, и разваливается, как только люди
    начинают ходить: измерено на клипе, где двое перемещаются вокруг робота —
    наблюдения одного человека размазывались по чужим кластерам, окно вставало
    на место, которое человек давно покинул, и в 45% сэмплов в кадре не было
    ни одного лица.

    Каждая рамка отдаётся ближайшему открытому треку, если тот не дальше
    `max_step` ширин лица; остальные начинают новый трек. Трек, которого не
    видно дольше `max_gap` сэмплов, закрывается — иначе двое, прошедшие мимо
    друг друга, склеились бы в одного.

    `boxes` хранит рамку на каждый сэмпл или None: длина списка равна числу
    сэмплов, и вызывающий код может обращаться к нему по номеру сэмпла.
    """
    if not faces:
        return []
    widths = [b[2] for boxes in faces for b in boxes]
    if not widths:
        return []
    face_width = float(np.median(widths))
    step = max(2.0, face_width * max_step)

    open_tracks = []          # {"boxes": [...], "last": индекс, "x": положение}
    for i, sample_boxes in enumerate(faces):
        free = list(sample_boxes)
        # Ближайшие пары разбираются первыми: иначе первый попавшийся трек
        # заберёт чужую рамку и вытеснит настоящего владельца.
        pairs = sorted(
            ((abs(b[0] + b[2] / 2.0 - t["x"]), ti, bi)
             for ti, t in enumerate(open_tracks)
             for bi, b in enumerate(free)),
            key=lambda p: p[0])
        taken_tracks, taken_boxes = set(), set()
        for distance, ti, bi in pairs:
            if distance > step or ti in taken_tracks or bi in taken_boxes:
                continue
            if i - open_tracks[ti]["last"] > max_gap:
                continue
            box = free[bi]
            open_tracks[ti]["boxes"][i] = box
            open_tracks[ti]["x"] = box[0] + box[2] / 2.0
            open_tracks[ti]["last"] = i
            taken_tracks.add(ti)
            taken_boxes.add(bi)
        for bi, box in enumerate(free):
            if bi in taken_boxes:
                continue
            fresh = [None] * len(faces)
            fresh[i] = box
            open_tracks.append({"boxes": fresh, "x": box[0] + box[2] / 2.0,
                                "last": i})

    needed = max(1, min_share * len(faces))
    kept = [t for t in open_tracks
            if sum(1 for b in t["boxes"] if b is not None) >= needed]
    if not kept:
        return []

    tracks = []
    for index, raw in enumerate(sorted(kept, key=lambda t: np.median(
            [b[0] + b[2] / 2.0 for b in t["boxes"] if b is not None]))):
        seen = [b for b in raw["boxes"] if b is not None]
        tracks.append(Track(
            index=index,
            centre=float(np.median([b[0] + b[2] / 2.0 for b in seen])),
            width=float(np.median([b[2] for b in seen])),
            boxes=raw["boxes"]))
    return tracks


def mouth_activity(frames_gray, tracks):
    """Насколько шевелится рот у каждого человека: (треков, сэмплов).

    Модуль разности соседних сэмплов в нижней трети рамки лица. Нормируется
    ПО КАЖДОМУ ТРЕКУ ОТДЕЛЬНО: у человека крупным планом абсолютная разность
    больше просто из-за размера области, и без своей нормировки он побеждал бы
    всегда, независимо от того, говорит ли.
    """
    frames = np.asarray(frames_gray)
    if frames.ndim == 4:
        frames = to_gray(frames)
    if not tracks or len(frames) < 2:
        return np.zeros((len(tracks), len(frames)))

    height, width = frames.shape[1:3]
    frames = frames.astype(np.int16)
    activity = np.zeros((len(tracks), len(frames)))

    for t, track in enumerate(tracks):
        for i in range(1, len(frames)):
            box = track.boxes[i]
            if box is None:
                continue
            bx, by, bw, bh = box[0], box[1], box[2], box[3]
            y0 = max(0, int(by + bh * MOUTH_BAND_Y[0]))
            y1 = min(height, int(by + bh * MOUTH_BAND_Y[1]))
            x0 = max(0, int(bx + bw * MOUTH_BAND_X[0]))
            x1 = min(width, int(bx + bw * MOUTH_BAND_X[1]))
            if y1 <= y0 or x1 <= x0:
                continue
            activity[t, i] = np.abs(frames[i, y0:y1, x0:x1]
                                    - frames[i - 1, y0:y1, x0:x1]).mean()

    # Нормировка ОБЩАЯ, а не по каждому треку. Потрековая ломала главное:
    # у неподвижного человека максимум — это его же шум, и после деления на
    # него шум выглядел полноценной речью. На эталоне молчащий получал 12%
    # экранного времени. Делить на площадь не нужно — метрика уже средняя по
    # пикселям, то есть от размера лица не зависит.
    peak = activity.max()
    return activity / peak if peak > 0 else activity


# Порог тишины: во сколько раз громкость сэмпла должна превышать фоновую,
# чтобы считаться звуком. Отсчитывается от процентилей самой дорожки, а не от
# абсолютного значения — уровень записи у стримеров разный.
SOUND_FLOOR_RATIO = 3.0
SOUND_MEDIAN_SHARE = 0.35


def audio_envelope(path, fps=SAMPLE_FPS, start=None, duration=None):
    """Громкость по сэмплам: RMS моно-дорожки в окне 1/fps.

    Считается тем же ffmpeg и в те же сэмплы, что и кадры, поэтому индекс
    громкости и индекс кадра — одно и то же число.
    """
    cmd = [FFMPEG, "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if duration is not None:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-ac", "1", "-ar", "16000", "-f", "s16le", "-"]

    raw = progress.run_cancellable(cmd, capture_output=True, timeout=600).stdout
    samples = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    per_window = max(1, 16000 // fps)
    count = len(samples) // per_window
    if count == 0:
        return np.zeros(0)
    windows = samples[:count * per_window].reshape(count, per_window)
    return np.sqrt((windows ** 2).mean(axis=1))


def sound_mask(envelope, length=None):
    """Где на дорожке вообще есть звук: булев массив.

    Гейт для монтажа. Рот шевелится и при жевании, смехе и кивках, и без этой
    проверки на эталонном клипе две склейки из трёх приходились на тишину:
    речь там начиналась на десятой секунде, а кадр переключался на третьей и
    четвёртой.

    Взято именно звучание, а не распознавание речи. Измерено на эталоне: гейт
    по распознаванию не даёт ничего сверх громкости (результат совпадает
    сэмпл в сэмпл), зато требует включённого ASR и верно заданного языка — с
    автоопределением whisper выдумал фразу ровно поверх той тишины, которую
    гейт должен был отсечь.
    """
    envelope = np.asarray(envelope, dtype=np.float64)
    if envelope.size == 0:
        return np.ones(length or 0, dtype=bool)
    threshold = max(np.percentile(envelope, 10) * SOUND_FLOOR_RATIO,
                    np.median(envelope) * SOUND_MEDIAN_SHARE)
    mask = envelope > threshold
    if length is not None and len(mask) != length:
        # Длины кадров и звука могут разойтись на хвостовой сэмпл; недостающее
        # считаем звучащим, чтобы гейт не заглушил конец клипа целиком.
        fixed = np.ones(length, dtype=bool)
        fixed[:min(length, len(mask))] = mask[:length]
        return fixed
    return mask


def speaker_timeline(activity, sound=None, hold=HOLD_SAMPLES,
                     dwell=DWELL_SAMPLES, activity_min=ACTIVITY_MIN):
    """Кто в кадре на каждом сэмпле: список индексов треков или None.

    Это машина состояний, а не argmax по столбцу. Сырой максимум менял лидера
    19 раз за 79 сэмплов — раз в секунду, то есть строб вместо монтажа.

    Правила, в порядке применения:
      1. Текущий кадр живёт минимум `dwell` сэмплов.
      2. Смена происходит, только если претендент лидирует `hold` сэмплов
         подряд и его активность выше `activity_min`.
      3. Если не активен никто — кадр остаётся где стоял. Тишина не повод
         двигаться.
      4. Если передана маска звука, склейка разрешена только там, где на
         дорожке вообще что-то звучит.

    Четвёртое правило появилось из замера, а не из осторожности. На эталонном
    клипе речь занимала 8 секунд из 20, а две склейки из трёх приходились на
    тишину: рот шевелится и когда человек жуёт, смеётся или кивает, и движение
    губ само по себе речью не является.

    None означает «говорящего ещё не было», а не ошибку: вызывающий код тогда
    сам решает, что показывать до первой реплики.
    """
    activity = np.asarray(activity, dtype=np.float64)
    if activity.size == 0:
        return []
    samples = activity.shape[1]

    current, since_change = None, 0
    candidate, candidate_run = None, 0
    timeline = []

    audible = None if sound is None else np.asarray(sound, dtype=bool)

    for i in range(samples):
        column = activity[:, i]
        leader = int(np.argmax(column)) if column.max() >= activity_min else None
        if audible is not None and i < len(audible) and not audible[i]:
            leader = None          # рот шевелится, но в тишине это не речь

        if leader is None or leader == current:
            candidate, candidate_run = None, 0
        elif leader == candidate:
            candidate_run += 1
        else:
            candidate, candidate_run = leader, 1

        if current is None and leader is not None:
            # Первый говорящий берёт кадр сразу: ждать нечего, кадр ещё нигде.
            current, since_change = leader, 0
            candidate, candidate_run = None, 0
        elif (candidate is not None and candidate_run >= hold
                and since_change >= dwell):
            current, since_change = candidate, 0
            candidate, candidate_run = None, 0
        else:
            since_change += 1

        timeline.append(current)
    return timeline


def speaker_segments(timeline):
    """Отрезки таймлайна между склейками: [(start, end), ...] по сэмплам.

    Та же роль, что у detect_shots для панорамы: внутри отрезка кадр ведёт
    ОДНОГО человека и имеет право ехать за ним плавно, а граница отрезка —
    склейка, через которую он обязан прыгнуть мгновенно. Рендер различает эти
    два случая только по этому списку, поэтому он и считается здесь, из того
    же таймлайна, а не угадывается по величине скачка: человек, шагнувший на
    полкадра, и смена говорящего дают одинаковый скачок и разное поведение.

    Ожидание до первой реплики (None) входит в первый отрезок: там кадр стоит,
    а переход к первому говорящему — такая же склейка, как и все остальные.
    """
    if not timeline:
        return []
    bounds = [0]
    for i in range(1, len(timeline)):
        if timeline[i] != timeline[i - 1]:
            bounds.append(i)
    bounds.append(len(timeline))
    return list(zip(bounds, bounds[1:]))


def _track_positions(track, samples):
    """Положение человека на каждом сэмпле без глобального сглаживания.

    Где детектор промахнулся, удерживается последнее известное место,
    а до первого появления — первое известное значение или центр трека.
    Дырка в детекции не должна ронять окно в ноль.
    """
    raw = [None] * samples
    for i in range(min(samples, len(track.boxes))):
        box = track.boxes[i]
        if box is not None:
            raw[i] = box[0] + box[2] / 2.0

    filled, last = [], track.centre
    for value in raw:
        if value is not None:
            last = value
        filled.append(last)
    # Назад до первого появления — тем же первым известным значением.
    first = next((v for v in raw if v is not None), track.centre)
    for i, value in enumerate(raw):
        if value is not None:
            break
        filled[i] = first

    return np.asarray(filled, dtype=np.float64)


def framing_from_speakers(timeline, tracks, crop_w, src_w, sample_w,
                          lead=SPEAKER_LEAD, deadzone=SPEAKER_DEADZONE):
    """Траектория из таймлайна: [(сэмпл, x), ...].

    Камера удерживает кадр при небольших покачиваниях лица в пределах 2%
    ширины кадрирования (с гистерезисом возврата при 1%). При заметном
    перемещении плавно сопровождает человека, возвращая лицо к внутренней
    границе зоны без постоянного жесткого центрирования.
    При смене говорящего сбрасывает состояние удержания и сразу устанавливает
    новую рамку без промежуточной панорамы.
    Координаты сохраняются дробными до передачи в рендер.
    """
    if not timeline or not tracks or not sample_w:
        return []

    scale = src_w / float(sample_w)
    x_max = max(0.0, float(src_w - crop_w))
    samples = len(timeline)
    tracking = [_track_positions(t, samples) for t in tracks]

    outer = crop_w * deadzone
    inner = crop_w * (SPEAKER_DEADZONE_INNER if deadzone == SPEAKER_DEADZONE else deadzone / 2.0)

    # Смещение считается от медиан: куда человек смотрит, задаётся расстановкой
    # людей в сцене, а не тем, где он оказался в этот конкретный сэмпл.
    shifts = []
    for track in tracks:
        others = [o.centre for o in tracks if o != track]
        if others:
            direction = 1.0 if float(np.mean(others)) > track.centre else -1.0
            shifts.append(direction * crop_w * lead)
        else:
            shifts.append(0.0)

    # Таблица для разрешения chosen:
    # 1. Если 0 <= chosen < len(tracks) — это прямой индекс в списке tracks (так возвращает speaker_timeline).
    # 2. Если chosen не в диапазоне, но равен legacy t.index — разрешаем его в соответствующий трек.
    by_legacy_id = {t.index: idx for idx, t in enumerate(tracks)}

    resolved = []
    for chosen in timeline:
        track_idx = None
        if chosen is not None:
            if isinstance(chosen, (int, np.integer)):
                if 0 <= chosen < len(tracks):
                    track_idx = int(chosen)
                elif chosen in by_legacy_id:
                    track_idx = by_legacy_id[chosen]
            elif chosen in by_legacy_id:
                track_idx = by_legacy_id[chosen]
        resolved.append(track_idx)

    # Разбиваем таймлайн на непрерывные реплики
    segments = []
    seg_start = 0
    for i in range(1, len(resolved)):
        if resolved[i] != resolved[seg_start]:
            segments.append((seg_start, i, resolved[seg_start]))
            seg_start = i
    segments.append((seg_start, len(resolved), resolved[seg_start]))

    path = []
    last_pos = None

    for start, end, track_idx in segments:
        length = end - start
        if track_idx is None:
            if last_pos is not None:
                fallback = last_pos
            else:
                fallback = float(min(max(tracks[0].centre * scale - crop_w / 2.0, 0.0), x_max))
            seg_xs = np.full(length, fallback, dtype=np.float64)
        else:
            raw_xs = np.zeros(length, dtype=np.float64)
            for local_idx, global_idx in enumerate(range(start, end)):
                centre = tracking[track_idx][global_idx] * scale
                person_x = centre + shifts[track_idx]
                desired_x = person_x - crop_w / 2.0
                raw_xs[local_idx] = float(min(max(desired_x, 0.0), x_max))

            if length >= 2:
                # Короткий симметричный фильтр [0.25, 0.5, 0.25] внутри реплики
                p = np.pad(raw_xs, (1, 1), mode="edge")
                smoothed_targets = 0.25 * p[:-2] + 0.5 * p[1:-1] + 0.25 * p[2:]
                smoothed_targets = np.clip(smoothed_targets, 0.0, x_max)
            else:
                smoothed_targets = raw_xs

            # Зона удержания с гистерезисом (outer 2% / inner 1%) относительно камеры
            seg_xs = np.zeros(length, dtype=np.float64)
            pos = float(smoothed_targets[0])
            is_following = False
            seg_xs[0] = pos

            for k in range(1, length):
                target = float(smoothed_targets[k])
                diff = target - pos
                abs_diff = abs(diff)

                if not is_following:
                    if abs_diff > outer:
                        is_following = True
                else:
                    if abs_diff <= inner:
                        is_following = False

                if is_following:
                    # Перемещаем рамку только настолько, чтобы вернуть лицо к внутренней границе зоны
                    if diff > inner:
                        pos = target - inner
                    elif diff < -inner:
                        pos = target + inner

                pos = float(min(max(pos, 0.0), x_max))
                seg_xs[k] = pos

        last_pos = float(seg_xs[-1])
        for local_idx, global_idx in enumerate(range(start, end)):
            path.append((global_idx, float(seg_xs[local_idx])))

    return path


def speaker_clarity(activity, activity_min=ACTIVITY_MIN,
                    ratio=SPEAKER_CLARITY_RATIO):
    """Насколько сигналу «кто говорит» можно верить: доля явных сэмплов.

    Явный — это когда лидер отрывается от второго хотя бы в `ratio` раз. Если
    таких сэмплов мало, движение рта в этом клипе разделяет людей плохо, и
    честнее отдать кадрирование ступени ниже, чем угадывать говорящего.

    Величина считается из самой активности и не требует разметки: разметка
    нужна была, чтобы понять, ЧТО мерить, а не чтобы мерить каждый раз.
    """
    activity = np.asarray(activity, dtype=np.float64)
    if activity.size == 0 or activity.shape[0] < 2:
        return 0.0
    clear = total = 0
    for i in range(activity.shape[1]):
        column = np.sort(activity[:, i])[::-1]
        if column[0] < activity_min:
            continue
        total += 1
        # Второй ровно на нуле — это не повод пропустить сэмпл, а самый явный
        # случай, какой бывает: говорит один и только он.
        clear += column[1] <= 1e-9 or column[0] / column[1] >= ratio
    return clear / total if total else 0.0
