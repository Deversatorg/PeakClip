"""Каким кодировщиком писать видео: аппаратным, если он работает, иначе x264.

Выбор делается ОДИН раз за процесс и в одном месте, потому что кодек задавался
в трёх: обрезка клипа, обрезка с прожигом субтитров и рендер вертикали. Три
копии настроек — это три способа разъехаться.

Замерено на RTX 3050 Ti (клип 45 с, горизонталь плюс вертикаль из одного
буфера):

    libx264 -preset veryfast -crf 20   35.6 с   54.3 МБ   (было)
    h264_nvenc -cq 27                  14.5 с   63.9 МБ   2.46x

Почему cq 27, а не меньше: аппаратный кодировщик менее экономен по битрейту,
чем x264. Замер SSIM против исходника на трёх настоящих клипах (игра, разговор,
вебка):

    cq 21  качество выше x264, файл в 2.2–2.3 раза тяжелее
    cq 25  качество выше x264, файл в 1.5 раза тяжелее
    cq 27  качество ниже на 0.0005–0.0008 SSIM, файл на 19–31% тяжелее
    cq 29  качество ниже заметно, файл как у x264

27 — это паритет по качеству в пределах четвёртого знака SSIM (глазом не
видно) при умеренной прибавке веса. Клипы потом заливать в сеть, поэтому
раздувать их вдвое ради лишней сотой SSIM смысла нет.

Параллельный запуск двух проходов поверх этого добавлял всего 8% (13.3 с
против 14.5 с): у карты один кодирующий чип, и два процесса делят его же.
Теперь все версии клипа кодируются одним процессом (см.
vertical.build_multi_output_cmd), и чип делят его выходы. На клипе 90 с
720p60 с четырьмя выходами он загружен на 100%: это и есть потолок прохода.

Отдать часть выходов процессору (горизонталь на libx264, вертикаль на NVENC)
замерено и отклонено: 74.0 с против 52.6 с на 16 ядрах, 116.5 с против 52.3 с
на шести, как в проде. x264 veryfast на 720p60 медленнее чипа даже на одном
выходе.

Переопределяется переменной окружения PEAKCLIP_ENCODER (`nvenc`, `libx264`,
`auto`) — по образцу PEAKCLIP_ASR_DEVICE в speech.py: когда нужно сравнить два
кодировщика на одном материале, это делается без правки кода.
"""
import os
import subprocess
import tempfile

from config import FFMPEG

NVENC_CQ = 27
NVENC_PRESET = "p4"

_X264_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
_NVENC_ARGS = ["-c:v", "h264_nvenc", "-preset", NVENC_PRESET,
               "-rc", "vbr", "-cq", str(NVENC_CQ), "-b:v", "0"]

_chosen = None


# Цветокоррекция клипа. Значения совпадают с фильтром FFmpeg `eq`; границы
# достаточно широкие для осмысленной правки, но не дают случайным движением
# превратить изображение в полностью белое/чёрное. Один словарь используется
# API, интерфейсом и сборщиком фильтра — диапазоны не могут разъехаться.
COLOR_GRADE_DEFAULTS = {
    "brightness": 0.0,
    "contrast": 1.0,
    "saturation": 1.0,
    "gamma": 1.0,
}
COLOR_GRADE_BOUNDS = {
    "brightness": (-0.5, 0.5),
    "contrast": (0.5, 2.0),
    "saturation": (0.0, 3.0),
    "gamma": (0.5, 2.0),
}


def normalize_color_grade(raw=None):
    """Вернуть полный безопасный набор параметров цветокоррекции."""
    values = dict(COLOR_GRADE_DEFAULTS)
    if not raw:
        return values
    for name, (low, high) in COLOR_GRADE_BOUNDS.items():
        try:
            value = float(raw.get(name, values[name]))
        except (AttributeError, TypeError, ValueError):
            continue
        values[name] = max(low, min(high, value))
    return values


def color_grade_filter(raw=None):
    """FFmpeg-фильтр цветокоррекции или пустая строка для нейтральных ручек.

    Фильтр намеренно один (`eq`), чтобы яркость, контраст, насыщенность и
    гамма считались за один проход по кадру. Его ставит вызывающий ДО libass:
    цветокор не должен менять цвет заголовка и субтитров.
    """
    values = normalize_color_grade(raw)
    if all(abs(values[name] - COLOR_GRADE_DEFAULTS[name]) < 1e-9
           for name in COLOR_GRADE_DEFAULTS):
        return ""
    return ("eq="
            f"brightness={values['brightness']:.3f}:"
            f"contrast={values['contrast']:.3f}:"
            f"saturation={values['saturation']:.3f}:"
            f"gamma={values['gamma']:.3f}")


def _nvenc_works():
    """Пробный прогон: секунда синтетического видео через h264_nvenc.

    Проверяется именно КОДИРОВАНИЕМ, а не наличием кодировщика в списке
    `ffmpeg -encoders`. Список показывает, с чем ffmpeg собран, а не что
    работает на этой машине: без драйвера, на чужой видеокарте или когда все
    сессии NVENC заняты другим приложением, кодировщик числится в списке и
    падает на первом кадре.

    Тот же приём, что спас GPU-распознавание речи (см. speech._smoke_test):
    там создание модели тоже проходило успешно, а падало только на первом
    настоящем вызове — и без пробы ошибка выглядела бы как «ASR недоступен».
    Здесь она выглядела бы как «клип не получился».
    """
    out = os.path.join(tempfile.gettempdir(), "peakclip_nvenc_probe.mp4")
    cmd = [FFMPEG, "-y", "-v", "error",
           "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30:duration=1",
           *_NVENC_ARGS, out]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=60)
        ok = result.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0
        if not ok:
            tail = (result.stderr or "").strip().splitlines()[-1:]
            print(f"  NVENC unavailable ({' '.join(tail) or 'probe failed'}); "
                  f"encoding with libx264.")
        return ok
    except (OSError, subprocess.SubprocessError) as e:
        print(f"  NVENC unavailable ({e}); encoding with libx264.")
        return False
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def video_args():
    """Аргументы `-c:v ...` для ffmpeg. Выбор кэшируется на весь процесс."""
    global _chosen
    if _chosen is not None:
        return list(_chosen)

    forced = os.environ.get("PEAKCLIP_ENCODER", "auto").lower()
    if forced in ("libx264", "x264", "cpu"):
        _chosen = _X264_ARGS
    elif forced in ("nvenc", "gpu"):
        _chosen = _NVENC_ARGS
    else:
        _chosen = _NVENC_ARGS if _nvenc_works() else _X264_ARGS

    print(f"Video encoder: {_chosen[1]}")
    return list(_chosen)


_NVENC_TITLE_ARGS = ["-c:v", "h264_nvenc", "-preset", "p1",
                     "-rc", "vbr", "-cq", str(NVENC_CQ), "-b:v", "0"]
_X264_TITLE_ARGS = ["-c:v", "libx264", "-preset", "ultrafast", "-threads", "4"]


def title_burn_args():
    """Аргументы видеокодировщика для быстрого интерактивного вшивания заголовка/субтитров.

    Использует аппаратный чип (NVENC p1) для минимальной задержки в UI,
    либо многопоточный x264 ultrafast при отсутствии GPU.
    """
    if video_args()[1] == "h264_nvenc":
        return list(_NVENC_TITLE_ARGS)
    return list(_X264_TITLE_ARGS)


def name():
    """Имя выбранного кодировщика — для логов и отчётов."""
    return video_args()[1]


_NVENC_INTERMEDIATE_ARGS = ["-c:v", "h264_nvenc", "-preset", NVENC_PRESET,
                            "-rc", "vbr", "-cq", "18", "-b:v", "0"]
_X264_INTERMEDIATE_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14"]


def intermediate_args():
    """Кодировщик промежуточного файла, который потом пережмёт нарезка.

    Качество выше, чем у готового клипа: второе сжатие не должно добавить
    заметных потерь к первому.
    """
    if video_args()[1] == "h264_nvenc":
        return list(_NVENC_INTERMEDIATE_ARGS)
    return list(_X264_INTERMEDIATE_ARGS)


_X264_BURNED_ARGS = ["-c:v", "libx264", "-preset", "ultrafast"]


def burned_copy_args():
    """Кодировщик копий клипа с прожжёнными субтитрами.

    На NVENC — те же настройки, что у чистой версии: чип тратит на кадр одно
    и то же при любом пресете (p1 замерен не быстрее p4), а файл с cq 27
    вдвое легче прежнего x264 ultrafast (62 МБ против 137 МБ на клипе 90 с).

    На x264 копии остаются на ultrafast, как было до общего прохода: veryfast
    на двух лишних выходах в квоте 6 ядер сделал проход медленнее прежних
    четырёх (184.6 с против 160.0 с).
    """
    args = video_args()
    return list(_X264_BURNED_ARGS) if args[1] == "libx264" else args


def cpu_budget():
    """Сколько ядер процессу на самом деле дали.

    os.cpu_count() в контейнере с `cpus: 6` честно отвечает числом ядер
    хоста: ограничение в Docker — это квота времени (cgroup cpu.max), а не
    список ядер. ffmpeg по нему заводит потоки на все ядра хоста, упирается в
    квоту, и планировщик душит процесс паузами.
    """
    count = os.cpu_count() or 1
    try:
        with open("/sys/fs/cgroup/cpu.max", encoding="ascii") as f:
            quota, period = f.read().split()[:2]
        if quota != "max":
            count = min(count, max(1, int(int(quota) / int(period) + 0.5)))
    except (OSError, ValueError):
        pass
    return count


def _threads_from_env(name, default):
    try:
        value = int(os.environ.get(name, ""))
        return value if value > 0 else default
    except ValueError:
        return default


def decode_thread_args():
    """Потоки декодера исходника (ставятся перед -i). См. filter_thread_args."""
    return ["-threads", str(_threads_from_env("PEAKCLIP_DECODE_THREADS", cpu_budget()))]


def filter_thread_args():
    """Потоки графа -filter_complex.

    Без явного числа ffmpeg берёт все ядра хоста. На одном графе вертикали
    без кодирования это было 42.2 с против 23.7 с с четырьмя потоками (16
    ядер). В полном проходе на четыре выхода, в контейнере с квотой 6 ядер,
    как в проде: 56.3 с с числами ffmpeg (16/16) против 52.3 с с этими
    (6 на декодер, 4 на фильтры). Соседние варианты — 3/4, 6/6 — в пределах
    шума, 6/2 медленнее (57.8 с). Ручки PEAKCLIP_DECODE_THREADS и
    PEAKCLIP_FILTER_THREADS — для замеров на другой машине.
    """
    return ["-filter_complex_threads",
            str(_threads_from_env("PEAKCLIP_FILTER_THREADS", min(4, cpu_budget())))]
