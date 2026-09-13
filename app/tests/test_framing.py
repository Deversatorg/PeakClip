"""Тесты анализа кадра: карты важности и детекция склеек.

Ни одного видеофайла — весь модуль framing, кроме sample_frames, принимает и
возвращает числа, поэтому синтетический массив здесь честнее реального клипа:
правильный ответ известен заранее. Белый квадрат, едущий слева направо, — это
полноценный тест карты движения, а на настоящем стриме пришлось бы спорить,
куда «на самом деле» смотрит зритель.

    py tests/test_framing.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import numpy as np

import config  # noqa: F401 - включает UTF-8 в stdout, иначе кириллица в отчёте падает
import framing as f
from framing import Track

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


def check_true(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        failures.append(name)


def moving_square(n=10, h=90, w=160, side=24, step=12, start=8):
    frames = np.zeros((n, h, w), np.uint8)
    for i in range(n):
        x = start + i * step
        frames[i, h // 3:h // 3 + side, x:x + side] = 255
    return frames


print("карта движения следит за тем, что движется")
frames = moving_square()
motion = f.motion_map(frames)
check("одна разность на каждую пару кадров", len(motion), len(frames) - 1)
peaks = motion.argmax(axis=1)
check_true("максимум едет вправо и не возвращается", bool(np.all(np.diff(peaks) >= 0)),
           f"(получено {list(map(int, peaks))})")

rng = np.random.default_rng(0)
still = np.repeat(rng.integers(0, 255, (1, 90, 160), dtype=np.uint8), 8, axis=0)
check("на статичном шуме движения нет вовсе", float(f.motion_map(still).max()), 0.0)

# Яркость сама по себе движением не является: неподвижный белый прямоугольник
# даёт ноль, и это то, чем карта движения отличается от карты заметности.
bright = np.zeros((6, 90, 160), np.uint8)
bright[:, 20:70, 100:140] = 255
check("неподвижное яркое пятно движением не считается", float(f.motion_map(bright).max()), 0.0)


print("карта заметности находит выделяющееся")
flat = np.full((3, 90, 160), 128, np.uint8)
row = f.saliency_map(flat)[0]
check_true("на равномерно сером карта плоская",
           (row.max() - row.min()) / max(row.mean(), 1e-12) < 0.05,
           f"(разброс/среднее = {(row.max() - row.min()) / max(row.mean(), 1e-12):.3f})")

# Проверяем в трёх местах кадра: отклик, привязанный к краю картинки, а не к
# объекту, прошёл бы одиночную проверку и провалил бы эту.
for lo, hi in [(16, 40), (72, 96), (120, 144)]:
    spot = np.full((2, 90, 160), 110, np.uint8)
    spot[:, 18:45, lo:hi] = 230
    got = int(f.saliency_map(spot)[0].argmax())
    check_true(f"объект на {lo}..{hi} найден", lo - 10 <= got <= hi + 10,
               f"(максимум на {got})")

check("на пустом входе карта пустая", f.saliency_map(np.empty((0, 4, 4), np.uint8)).shape[0], 0)

# Остаток восстанавливается умножением спектра на exp(residual − log|spectrum|),
# то есть делением на амплитуду. У однотонного кадра все гармоники, кроме
# нулевой, РАВНЫ нулю, и без добавки 1e-8 под логарифмом множитель ушёл бы в
# бесконечность, а произведение 0·inf — в NaN. Карта важности после этого
# состоит из NaN целиком, argmax возвращает нуль, и рамка молча встаёт в левый
# край кадра — сбой, который на готовом клипе выглядит как «неудачное решение»,
# а не как ошибка. Проверяются все три вырожденных случая.
for name, degenerate in (("однотонный серый", np.full((3, 16, 32), 128, np.uint8)),
                         ("чёрный кадр", np.zeros((3, 16, 32), np.uint8)),
                         ("белый кадр", np.full((3, 16, 32), 255, np.uint8))):
    check_true(f"{name}: карта конечна, без NaN",
               bool(np.isfinite(f.saliency_map(degenerate)).all()))
check_true("и общая карта важности на нём тоже конечна",
           bool(np.isfinite(f.importance_map(np.zeros((3, 16, 32), np.uint8))).all()))


print("общая карта важности выровнена по сэмплам")
# Движение — это разности, оно на кадр короче. Если не выровнять, вся
# дальнейшая арифметика по времени поедет на один сэмпл, а заметить это на
# готовом клипе почти невозможно.
importance = f.importance_map(frames)
check("на каждый сэмпл своя строка", importance.shape, (len(frames), frames.shape[-1]))
check_true("значения нормированы в [0, 1]",
           importance.min() >= 0 and abs(importance.max() - 1.0) < 1e-9)
check_true("важное место совпадает с квадратом",
           abs(int(importance[-1].argmax()) - int(f.motion_map(frames)[-1].argmax())) < 40)


print("склейки: рамке разрешено прыгать только здесь")
scene_a = np.full((6, 90, 160), 40, np.uint8)
scene_b = np.full((6, 90, 160), 210, np.uint8)
cut = np.concatenate([scene_a, scene_b])
shots = f.detect_shots(cut)
check("две сцены — два сегмента", len(shots), 2)
check("граница ровно там, где сменилась сцена", shots[0], (0, 6))
check("второй сегмент идёт до конца", shots[1], (6, 12))

check("однородная последовательность — один сегмент", len(f.detect_shots(scene_a)), 1)
check("на пустом входе сегментов нет", f.detect_shots(np.empty((0, 4, 4), np.uint8)), [])
check("один кадр — один сегмент", f.detect_shots(scene_a[:1]), [(0, 1)])

# Плавное затемнение склейкой не является: иначе каждый фейд рвал бы траекторию
# на куски и рамка прыгала бы посреди спокойной сцены. Кадры фактурные, а не
# заливка одним тоном: у заливки вся гистограмма стоит в одном столбце и любой
# сдвиг яркости переносит её целиком, чего на реальном материале не бывает.
texture = rng.integers(0, 90, (90, 160), dtype=np.uint8)
fade = np.stack([np.clip(texture.astype(np.int16) + v, 0, 255).astype(np.uint8)
                 for v in range(0, 120, 10)])
check_true("плавное изменение яркости за склейку не принимается",
           len(f.detect_shots(fade)) == 1,
           f"(найдено сегментов: {len(f.detect_shots(fade))})")

# А непрерывное быстрое движение — тем более: в шутере поворот камеры двигает
# гистограмму не слабее монтажного стыка, и с абсолютным порогом детектор
# нарезал реальные клипы на куски по два сэмпла.
shaky = rng.integers(0, 255, (14, 90, 160), dtype=np.uint8)
check_true("непрерывная тряска склейками не считается",
           len(f.detect_shots(shaky)) == 1,
           f"(найдено сегментов: {len(f.detect_shots(shaky))})")

# Но настоящий стык посреди тряски найтись обязан.
mixed = np.concatenate([rng.integers(0, 120, (7, 90, 160), dtype=np.uint8),
                        rng.integers(140, 255, (7, 90, 160), dtype=np.uint8)])
check("стык посреди тряски найден", len(f.detect_shots(mixed)), 2)

# Минимальная длина сегмента — главная защита от дёрганья: она ограничивает,
# как часто рамке вообще разрешено прыгать, независимо от того, насколько точен
# детектор. Четыре сцены подряд по три сэмпла должны слиться, а не дать четыре
# разрешения на прыжок за три секунды.
rapid = np.concatenate([np.full((3, 90, 160), v, np.uint8) for v in (30, 200, 40, 210)])
segments = f.detect_shots(rapid)
check_true("границы ближе полутора секунд слипаются",
           all(b - a >= f.SHOT_MIN_SAMPLES or (a, b) == segments[-1] for a, b in segments),
           f"(получено {segments})")
check_true("и таких сегментов заведомо меньше, чем смен яркости",
           len(segments) < 4, f"(получено {len(segments)})")



print("1b: неподвижная рамка встаёт туда, где важное")
SRC_W, CROP_W, SAMPLE_W = 1920, 608, 480


def hump(centres, width=SAMPLE_W, sigma=30.0):
    """Карта важности с гауссовым горбом в заданном столбце на каждом сэмпле."""
    xs = np.arange(width)
    return np.stack([np.exp(-((xs - c) ** 2) / (2 * sigma ** 2)) for c in centres])


for column, where in [(80, "слева"), (240, "по центру"), (400, "справа")]:
    x, confidence = f.best_static_x(hump([column] * 20), CROP_W, SRC_W)
    want = column * SRC_W / SAMPLE_W
    check_true(f"горб {where} попадает в окно", x <= want <= x + CROP_W,
               f"(окно {x}..{x + CROP_W}, важное на {want:.0f})")
    check_true(f"и уверенность выше порога ({where})", confidence > f.STATIC_MIN_CONFIDENCE,
               f"(получено {confidence:.2f})")

# Плоская карта — это отказ, а не выбор: ставить рамку некуда, и уверенность
# обязана уйти ниже порога, чтобы каскад откатился на блюр.
_, flat_confidence = f.best_static_x(np.ones((20, SAMPLE_W)), CROP_W, SRC_W)
check_true("на плоской карте уверенности нет", flat_confidence < f.STATIC_MIN_CONFIDENCE,
           f"(получено {flat_confidence:.2f})")
check("пустая карта не роняет расчёт", f.best_static_x(np.zeros((0, 0)), CROP_W, SRC_W), (0, 0.0))


print("2a: траектория ведёт себя как оператор")
still = f.solve_path(hump([240] * 30), [(0, 30)], CROP_W, SRC_W)
check("на каждый сэмпл своя позиция", len(still), 30)
check("неподвижное важное — неподвижная рамка", len({x for _, x in still}), 1)
check("и нулевой размах", f.trajectory_spread(still), 0.0)

moving = f.solve_path(hump(np.linspace(60, 420, 30)), [(0, 30)], CROP_W, SRC_W)
xs = np.array([x for _, x in moving])
check_true("за едущим важным рамка едет", f.trajectory_spread(moving) > 500,
           f"(размах {f.trajectory_spread(moving):.0f}px)")
check_true("монотонно, без осцилляции", bool(np.all(np.diff(xs) >= 0)),
           f"(шагов назад: {int((np.diff(xs) < 0).sum())})")

# Квадратичный штраф за смещение существует ради этой проверки: у линейного
# переезд одним прыжком стоит столько же, сколько плавный, и оптимум
# телепортируется через весь кадр за один сэмпл.
jumped = hump([80] * 15 + [400] * 15)
inside = f.solve_path(jumped, [(0, 30)], CROP_W, SRC_W)
steps = np.abs(np.diff([x for _, x in inside]))
check_true("внутри сегмента рамка не телепортируется",
           steps.max() < (SRC_W - CROP_W) / 3,
           f"(максимальный шаг {steps.max():.0f}px из {SRC_W - CROP_W})")
check_true("но переезд всё же происходит", f.trajectory_spread(inside) > 500,
           f"(размах {f.trajectory_spread(inside):.0f}px)")

# А на склейке — наоборот: обязана прыгнуть. Панорамирование через монтажный
# стык и есть тот артефакт, по которому наивную реализацию видно сразу.
across = f.solve_path(jumped, [(0, 15), (15, 30)], CROP_W, SRC_W)
boundary = abs(dict(across)[15] - dict(across)[14])
check_true("через склейку — мгновенный скачок", boundary > (SRC_W - CROP_W) / 2,
           f"(шаг на границе {boundary}px)")
check_true("внутри сегментов при этом по-прежнему тихо",
           max(abs(dict(across)[i + 1] - dict(across)[i])
               for i in list(range(14)) + list(range(15, 29))) == 0,
           "(сегменты однородны, двигаться внутри них незачем)")

check("пустая карта — пустая траектория", f.solve_path(np.zeros((0, 0)), [], CROP_W, SRC_W), [])
check("размах пустой траектории — ноль", f.trajectory_spread([]), 0.0)


print("2b: лица добавляются к карте бонусом")
# Детектор здесь не запускается: face_map принимает готовые рамки, поэтому
# проверять можно без модели, без opencv и без единого кадра.
faces_left = [[(60.0, 40.0, 40.0, 50.0, 0.9)]] * 12
bonus = f.face_map(faces_left, SAMPLE_W)
check("на каждый кадр своя строка", bonus.shape, (12, SAMPLE_W))
check_true("бонус стоит там, где лицо",
           60 <= int(bonus[0].argmax()) <= 100, f"(максимум на {int(bonus[0].argmax())})")
check_true("и нормирован", abs(bonus.max() - 1.0) < 1e-9)

# Крупный план весит больше лица в углу вебки: вес пропорционален площади.
big = f.face_map([[(200.0, 40.0, 120.0, 150.0, 0.9)]], SAMPLE_W)
small = f.face_map([[(200.0, 40.0, 20.0, 25.0, 0.9)]], SAMPLE_W)
check_true("крупное лицо даёт более широкий бонус",
           (big[0] > 0.5).sum() > (small[0] > 0.5).sum(),
           f"({(big[0] > 0.5).sum()} против {(small[0] > 0.5).sum()} столбцов)")

# Два лица рядом складываются — это случай разговора с гостями.
pair = f.face_map([[(100.0, 40.0, 40.0, 50.0, 0.9), (140.0, 40.0, 40.0, 50.0, 0.9)]], SAMPLE_W)
one = f.face_map([[(100.0, 40.0, 40.0, 50.0, 0.9)]], SAMPLE_W)
check_true("два лица рядом дают более широкую область",
           (pair[0] > 0.5).sum() > (one[0] > 0.5).sum())
check("без лиц карта пустая", f.face_map([], SAMPLE_W).shape[0], 0)
check("кадр без лиц не пропускается, а даёт нули",
      float(f.face_map([[]], SAMPLE_W).max()), 0.0)

# Ровно тот регресс, который эталон показал на game_webcam_left: широкая
# энергия анимированных баннеров у правого края перевешивает узкий бугор лица,
# и рамка уезжает от человека. Лицо слева, «баннеры» справа.
banner = np.zeros((12, SAMPLE_W))
banner[:, 380:] = 1.0
face_boxes = [[(60.0, 40.0, 40.0, 50.0, 0.95)]] * 12
without = f.best_static_x(f._normalise(banner), CROP_W, SRC_W)[0]
with_faces = f.best_static_x(
    f._normalise(banner + f.FACE_WEIGHT * f.face_map(face_boxes, SAMPLE_W)),
    CROP_W, SRC_W)[0]
face_x = 80 * SRC_W / SAMPLE_W
check_true("без лиц рамку уводит на баннеры", without > SRC_W / 2,
           f"(x={without})")
check_true("с лицами рамка возвращается на человека",
           with_faces <= face_x <= with_faces + CROP_W,
           f"(окно {with_faces}..{with_faces + CROP_W}, лицо на {face_x:.0f})")

# Подавление рекламных баннеров на краю экрана с помощью center_prior:
# в центре умеренная активность геймплея, справа яркий мерцающий баннер
content = np.zeros((12, SAMPLE_W))
content[:, 180:300] = 0.5
content[:, 380:] = 1.0
game_center = (SRC_W - CROP_W) // 2
without_prior = f.best_static_x(f._normalise(content), CROP_W, SRC_W)[0]
with_prior = f.best_static_x(f._normalise(content), CROP_W, SRC_W, center_prior=game_center)[0]
check_true("без center_prior рамку уводит на баннеры", without_prior > SRC_W * 0.6)
check_true("с center_prior рамка удерживается в центре, игнорируя баннеры",
           abs(with_prior - game_center) <= 50,
           f"(получено x={with_prior}, ожидалось около {game_center})")

# Лицо не заменяет карту важности и не обнуляет её: на геймплее без вебки
# рамке иначе стало бы не за что цепляться.
base = f.importance_map(moving_square())
with_none = f.importance_map(moving_square(), faces=None)
check_true("без лиц карта важности прежняя", np.allclose(base, with_none))

print("2b деградирует без модели, а не падает")
_real_path = f.face_model_path
f.face_model_path = lambda: None
try:
    check("без модели детекция объявляется недоступной", f.faces_available(), False)
    empty = f.detect_faces(np.zeros((4, 40, 60, 3), np.uint8))
    check("и возвращает по пустому списку на кадр", empty, [[], [], [], []])
finally:
    f.face_model_path = _real_path

print("цвет и серый")
colour = np.zeros((3, 8, 10, 3), np.uint8)
colour[..., 2] = 255                      # чистый красный в порядке BGR
gray = f.to_gray(colour)
check("цветной кадр сворачивается в серый", gray.shape, (3, 8, 10))
check_true("красный даёт ~76 по BT.601, а не 255 и не 29",
           74 <= int(gray[0, 0, 0]) <= 78, f"(получено {int(gray[0, 0, 0])})")
already = np.zeros((3, 8, 10), np.uint8)
check_true("серый вход возвращается как есть", f.to_gray(already) is already)


print("E1: треки людей")
# Три человека стоят на своих местах весь клип. Рамки чуть дрожат — детектор
# никогда не даёт два одинаковых прямоугольника подряд.
N = 40
jitter = np.random.default_rng(1).normal(0, 2, (N, 3))
faces_three = [[(120 + jitter[i, 0], 40, 30, 38, 0.9),
                (240 + jitter[i, 1], 40, 30, 38, 0.9),
                (380 + jitter[i, 2], 40, 30, 38, 0.9)] for i in range(N)]
tracks = f.track_faces(faces_three)
check("три человека — три трека", len(tracks), 3)
check_true("центры примерно там, где люди",
           all(abs(t.centre - c) < 10 for t, c in zip(tracks, (135, 255, 395))),
           f"(получено {[round(t.centre) for t in tracks]})")
check_true("треки отсортированы слева направо",
           [t.centre for t in tracks] == sorted(t.centre for t in tracks))
check_true("на каждый сэмпл своя рамка", all(len(t.boxes) == N for t in tracks))

# Ложное срабатывание детектора человеком не становится.
flicker = [list(row) for row in faces_three]
for i in (5, 6):
    flicker[i] = flicker[i] + [(60.0, 90, 12, 14, 0.7)]
check("мелькнувшая рамка отброшена", len(f.track_faces(flicker)), 3)

# Две рамки, присутствующие ОДНОВРЕМЕННО, — это два человека, как бы близко
# они ни стояли. Привязка идёт от кадра к кадру, и один трек не может
# забрать две рамки одного сэмпла.
close = [[(200.0, 40, 30, 38, 0.9), (215.0, 40, 30, 38, 0.9)] for _ in range(N)]
check("две одновременные рамки — два человека", len(f.track_faces(close)), 2)

# А вот идущий человек обязан остаться ОДНИМ треком. Ради этого привязка и
# заменила кластеризацию: та строила не людей, а места, и на клипе, где двое
# ходят вокруг робота, окно вставало на покинутую точку — в 45% сэмплов в
# кадре не оставалось ни одного лица.
walker = [[(40.0 + i * 8, 40, 30, 38, 0.9)] for i in range(N)]
tracks_walk = f.track_faces(walker)
check("идущий человек — один трек", len(tracks_walk), 1)
check_true("и его рамка известна на каждом сэмпле",
           all(b is not None for b in tracks_walk[0].boxes))

# Пропажа на несколько сэмплов (отвернулся) человека не теряет.
blink = [list(row) for row in walker]
for i in (12, 13, 14):
    blink[i] = []
check("короткая пропажа трек не рвёт", len(f.track_faces(blink)), 1)

# А длинная — рвёт: иначе двое, прошедшие мимо друг друга, склеились бы.
gone = [list(row) for row in walker]
for i in range(8, 8 + f.TRACK_MAX_GAP_SAMPLES + 4):
    gone[i] = []
check_true("длинная пропажа считается другим человеком",
           len(f.track_faces(gone, min_share=0.1)) >= 2,
           f"(получено {len(f.track_faces(gone, min_share=0.1))})")
check("без лиц треков нет", f.track_faces([]), [])
check("кадры без единого лица тоже", f.track_faces([[], [], []]), [])


print("E2: активность рта")
# Кадры: у левого человека в области рта что-то меняется, у правого — нет.
H, W = 120, 480


def talking_frames(n, movers):
    """movers: {индекс трека: говорит ли} — двигаем прямоугольник во рту."""
    out = np.full((n, H, W), 60, np.uint8)
    for i in range(n):
        for k, cx in enumerate((135, 255, 395)):
            out[i, 40:78, cx - 15:cx + 15] = 150            # само лицо
            if movers.get(k):
                # Рот: яркость скачет от кадра к кадру.
                out[i, 63:79, cx - 9:cx + 9] = 40 if i % 2 else 220
    return out


frames_left = talking_frames(N, {0: True})
activity = f.mouth_activity(frames_left, tracks)
check("строка на трек, столбец на сэмпл", activity.shape, (3, N))
check_true("говорящий выделяется", activity[0, 1:].mean() > 0.5,
           f"(получено {activity[0, 1:].mean():.2f})")
check_true("молчащие дают ноль",
           activity[1].max() == 0 and activity[2].max() == 0,
           f"(получено {activity[1].max():.3f} и {activity[2].max():.3f})")

# Нормировка по треку: у человека крупным планом абсолютная разность больше
# просто из-за размера области, и без своей нормировки он побеждал бы всегда.
# Проверяем на разной амплитуде движения при одинаковой геометрии.
loud_quiet = np.full((N, H, W), 60, np.uint8)
for i in range(N):
    for cx, swing in ((135, (40, 220)), (395, (58, 64))):
        loud_quiet[i, 40:78, cx - 15:cx + 15] = 150
        loud_quiet[i, 63:79, cx - 9:cx + 9] = swing[i % 2]
pair = [Track(0, 135, 30, [(120.0, 40, 30, 38, 0.9)] * N),
        Track(1, 395, 30, [(380.0, 40, 30, 38, 0.9)] * N)]
both = f.mouth_activity(loud_quiet, pair)
# Нормировка ОБЩАЯ, и это принципиально. Потрековая (делить каждого на его
# собственный максимум) ломала главное: у неподвижного человека максимум — его
# же шум, после деления шум выглядел речью, и на эталоне молчащий получал 12%
# экранного времени. Делить на площадь не нужно — метрика уже средняя по
# пикселям и от размера лица не зависит.
check_true("громкий выходит на единицу", abs(both[0].max() - 1.0) < 1e-9,
           f"(получено {both[0].max():.2f})")
check_true("тихий остаётся заметно ниже, а не подтягивается к нему",
           both[1].max() < 0.5,
           f"(получено {both[1].max():.2f})")
check("один кадр активности не даёт", f.mouth_activity(frames_left[:1], tracks).shape, (3, 1))


print("E3: таймлайн — машина состояний, а не argmax")
def alternating(n, period, tracks_count=2, amp=1.0):
    a = np.zeros((tracks_count, n))
    for i in range(n):
        a[(i // period) % tracks_count, i] = amp
    return a


# Смена говорящего раз в 3 секунды (12 сэмплов) — кадр обязан следовать.
timeline = f.speaker_timeline(alternating(48, 12))
changes = sum(1 for a, b in zip(timeline, timeline[1:]) if a != b)
check_true("за чередованием кадр идёт", changes >= 3, f"(смен {changes})")
check_true("и не чаще, чем разрешено", changes <= 4, f"(смен {changes})")

# Всплеск в один сэмпл кадр не рвёт — ради этого и заведено удержание.
steady = np.zeros((2, 40)); steady[0] = 1.0; steady[1, 20] = 1.0
check("одиночный всплеск смены не вызывает",
      len(set(f.speaker_timeline(steady))), 1)

# Минимальная пауза между склейками соблюдается даже при бешеном сигнале.
chaos = alternating(60, 1)
tl = f.speaker_timeline(chaos)
gaps, last = [], 0
for i in range(1, len(tl)):
    if tl[i] != tl[i - 1]:
        gaps.append(i - last); last = i
check_true("склейки не чаще минимальной паузы",
           all(g >= f.DWELL_SAMPLES for g in gaps), f"(промежутки {gaps})")

# Тишина — не повод двигаться.
quiet = np.zeros((2, 30)); quiet[0, :5] = 1.0
tl_quiet = f.speaker_timeline(quiet)
check("после реплики кадр остаётся на говорившем", len(set(tl_quiet[5:])), 1)
check("и это тот, кто говорил", tl_quiet[-1], 0)
check("до первой реплики кадра нет", f.speaker_timeline(np.zeros((2, 10)))[0], None)
check("пустая активность — пустой таймлайн", f.speaker_timeline(np.zeros((0, 0))), [])


# Гейт по звуку. Рот шевелится и при жевании, смехе и кивках: на эталоне две
# склейки из трёх приходились на тишину — речь начиналась на десятой секунде,
# а кадр переключался на третьей и четвёртой.
talk_then_quiet = np.zeros((2, 40))
talk_then_quiet[0, :10] = 1.0        # первый говорит
talk_then_quiet[1, 10:] = 1.0        # второй «говорит», но в тишине
quiet_after = np.zeros(40, dtype=bool); quiet_after[:10] = True
check("без гейта кадр уходит ко второму",
      f.speaker_timeline(talk_then_quiet)[-1], 1)
check("с гейтом остаётся на том, кто говорил при звуке",
      f.speaker_timeline(talk_then_quiet, sound=quiet_after)[-1], 0)

# Маска порогом отсекает фон, а не абсолютным уровнем: запись у всех разная.
envelope = np.concatenate([np.full(10, 0.001), np.full(10, 0.05),
                           np.full(10, 0.001), np.full(10, 0.08)])
mask = f.sound_mask(envelope)
check_true("тихие участки помечены тишиной",
           not mask[:10].any() and not mask[20:30].any(), f"(получено {mask.astype(int)})")
check_true("громкие — звуком", mask[10:20].all() and mask[30:].all())

# Дорожка и кадры могут разойтись на хвостовой сэмпл. Недостающее считаем
# звучащим: иначе гейт заглушил бы конец клипа целиком.
short = f.sound_mask(envelope[:35], length=40)
check("длина подгоняется под кадры", len(short), 40)
check_true("хвост не считается тишиной", bool(short[-1]))
check_true("пустая дорожка гейт не включает", f.sound_mask(np.zeros(0), length=5).all())


# Мера уверенности ступени. Появилась после того, как размеченный эталон
# опроверг монтаж: на клипе с пятью людьми он давал 50% попаданий против 65%
# у неподвижной рамки, потому что неречевое движение рта (смех, кивки) там
# перебивало речь — человек, не сказавший ни слова, имел пик активности выше,
# чем говоривший половину клипа.
sharp = np.zeros((3, 30))
sharp[0, :15] = 1.0; sharp[1, 15:] = 1.0        # лидер всегда один и явный
check_true("явный сигнал даёт высокую уверенность",
           f.speaker_clarity(sharp) > f.SPEAKER_MIN_CLARITY,
           f"(получено {f.speaker_clarity(sharp):.2f})")

murky = np.full((3, 30), 0.9)                   # все шевелят ртом одинаково
check_true("неразделимый сигнал уверенности не даёт",
           f.speaker_clarity(murky) < f.SPEAKER_MIN_CLARITY,
           f"(получено {f.speaker_clarity(murky):.2f})")

check("одному человеку не с кем спорить", f.speaker_clarity(np.ones((1, 10))), 0.0)
check("на пустой активности уверенности нет", f.speaker_clarity(np.zeros((0, 0))), 0.0)
check("на тишине тоже", f.speaker_clarity(np.zeros((3, 20))), 0.0)


print("F1: положения из таймлайна")
two = [Track(0, 120, 30, [None] * 10), Track(1, 360, 30, [None] * 10)]
path = f.framing_from_speakers([0] * 5 + [1] * 5, two, CROP_W, SRC_W, SAMPLE_W)
xs = [x for _, x in path]
check("на каждый сэмпл своё положение", len(path), 10)
check("ровно два положения, без промежуточных", len(set(xs)), 2)
check_true("переход мгновенный, одним скачком",
           sum(1 for a, b in zip(xs, xs[1:]) if a != b) == 1,
           f"(получено {xs})")
check_true("левый человек попадает в своё окно",
           xs[0] <= 120 * SRC_W / SAMPLE_W <= xs[0] + CROP_W,
           f"(окно {xs[0]}..{xs[0] + CROP_W})")
check_true("правый — в своё",
           xs[-1] <= 360 * SRC_W / SAMPLE_W <= xs[-1] + CROP_W,
           f"(окно {xs[-1]}..{xs[-1] + CROP_W})")

# Смещение от центра: место оставляется ПЕРЕД лицом, в сторону собеседника,
# значит сам человек стоит с противоположной стороны окна, а не по центру.
left_centre = 120 * SRC_W / SAMPLE_W
right_centre = 360 * SRC_W / SAMPLE_W
check_true("у левого запас справа, там где собеседник",
           left_centre < xs[0] + CROP_W / 2,
           f"(человек на {left_centre:.0f}, центр окна {xs[0] + CROP_W // 2})")
check_true("у правого — зеркально, запас слева",
           right_centre > xs[-1] + CROP_W / 2,
           f"(человек на {right_centre:.0f}, центр окна {xs[-1] + CROP_W // 2})")

one = [Track(0, 240, 30, [None] * 6)]
check("одинокий трек даёт одно положение",
      len({x for _, x in f.framing_from_speakers([0] * 6, one, CROP_W, SRC_W, SAMPLE_W)}), 1)
check("без треков траектории нет",
      f.framing_from_speakers([0, 0], [], CROP_W, SRC_W, SAMPLE_W), [])

# Границы реплик — то, по чему рендер отличает склейку (прыгнуть) от шага
# человека (плавно доехать). Считаются из таймлайна, а не угадываются по
# величине скачка: оба случая дают одинаковый скачок и разное поведение.
check("реплики режут таймлайн на отрезки",
      f.speaker_segments([0, 0, 0, 1, 1, 0, 0]), [(0, 3), (3, 5), (5, 7)])
check("ожидание до первой реплики — отдельный отрезок",
      f.speaker_segments([None, None, 1, 1]), [(0, 2), (2, 4)])
check("один говорящий — один отрезок", f.speaker_segments([0] * 5), [(0, 5)])
check("пустой таймлайн — без отрезков", f.speaker_segments([]), [])


print("геометрия сэмпла")
check("16:9 даёт пропорциональную высоту", f.sample_height(1920, 1080, width=480), 270)
check("4:3 тоже", f.sample_height(1440, 1080, width=480), 360)
check("высота всегда чётная", f.sample_height(1920, 1079, width=480) % 2, 0)
check("вырожденный источник не роняет расчёт", f.sample_height(0, 0), 2)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
