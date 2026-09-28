"""Проверка выбора устройства (CPU/GPU) для faster-whisper: speech._get_model,
speech._gpu_available, speech._smoke_test.

Без реальной GPU и без faster-whisper библиотеки: WhisperModel подменяется
фейковым классом, ctranslate2 — прямой подменой speech._gpu_available.
Реальный прогон на живом железе (см. историю коммита) показал критичное:
WhisperModel(device="cuda") успешно СОЗДАЁТСЯ даже когда рантайм cuBLAS
физически отсутствует — ошибка всплывает только на первом transcribe(). Без
smoke-теста внутри _get_model эта ошибка ушла бы наружу из
get_speech_segments и читалась бы как "ASR недоступен для этого клипа"
(силент откат на нарезку по паузам), а не как "откатились на CPU" — потеря
функциональности, а не просто упущенное ускорение. Тесты ниже фиксируют
именно это поведение.

    py tests/test_asr_device.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import config  # noqa: F401 - UTF-8 stdout
import speech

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


class FakeModel:
    """Стоит вместо faster_whisper.WhisperModel: не грузит никаких весов,
    просто запоминает, с чем была создана и сколько раз транскрибировала."""

    def __init__(self, model_size, device, compute_type, fail_transcribe=False):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.fail_transcribe = fail_transcribe
        self.transcribe_calls = 0

    def transcribe(self, audio, **kwargs):
        self.transcribe_calls += 1
        if self.fail_transcribe:
            # Тот самый паттерн: ошибка не при создании модели, а при первом
            # реальном transcribe() — библиотека честно эмулирует, что видела
            # реальная cuBLAS-поломка.
            raise RuntimeError("Library cublas64_12.dll is not found or cannot be loaded")
        return iter([]), type("Info", (), {"language": "ru"})()


def _install_fake_whisper(fail_transcribe_on_cuda=False):
    """Подменяет faster_whisper.WhisperModel на FakeModel — вызывающий
    _get_model импортирует его локально (`from faster_whisper import
    WhisperModel`), поэтому патчить нужно атрибут модуля, а не имя в speech."""
    import faster_whisper

    def factory(model_size, device, compute_type):
        return FakeModel(model_size, device, compute_type,
                         fail_transcribe=(fail_transcribe_on_cuda and device == "cuda"))

    real_cls = faster_whisper.WhisperModel
    faster_whisper.WhisperModel = factory
    return real_cls


def _restore_whisper(real_cls):
    import faster_whisper
    faster_whisper.WhisperModel = real_cls


def _reset_speech_state():
    speech._model_cache.clear()
    speech._gpu_status = None


print("_gpu_available: кэшируется, не проверяет заново на каждый вызов")
_reset_speech_state()
calls = []


class FakeCT2:
    @staticmethod
    def get_cuda_device_count():
        calls.append(1)
        return 1


real_ct2_module = sys.modules.get("ctranslate2")
sys.modules["ctranslate2"] = FakeCT2
try:
    first = speech._gpu_available()
    second = speech._gpu_available()
finally:
    if real_ct2_module is not None:
        sys.modules["ctranslate2"] = real_ct2_module
    else:
        del sys.modules["ctranslate2"]

check("первый вызов видит GPU", first, True)
check("второй вызов даёт тот же ответ", second, True)
check("но проверка сделана только один раз (закэширована)", len(calls), 1)


print()
print("_gpu_available: любая ошибка probe -> False, не исключение наружу")
_reset_speech_state()


class BrokenCT2:
    @staticmethod
    def get_cuda_device_count():
        raise RuntimeError("cublas64_12.dll is not found or cannot be loaded")


real_ct2_module = sys.modules.get("ctranslate2")
sys.modules["ctranslate2"] = BrokenCT2
try:
    result = speech._gpu_available()
finally:
    if real_ct2_module is not None:
        sys.modules["ctranslate2"] = real_ct2_module
    else:
        del sys.modules["ctranslate2"]

check("сломанный probe читается как 'нет GPU', не как ошибка", result, False)


print()
print("_get_model: без явного device выбирает cuda, когда GPU видна")
_reset_speech_state()
speech._gpu_status = True  # эмулируем "probe нашёл рабочую GPU"
real_cls = _install_fake_whisper(fail_transcribe_on_cuda=False)
try:
    model = speech._get_model("small")
finally:
    _restore_whisper(real_cls)

check("устройство — cuda", model.device, "cuda")
check("compute_type по умолчанию для cuda — float16", model.compute_type, "float16")
check_true("smoke-test реально прогнал transcribe (иначе поломка GPU "
           "обнаружилась бы только на настоящем клипе)",
           model.transcribe_calls >= 1, f"(вызовов {model.transcribe_calls})")


print()
print("_get_model: без GPU выбирает cpu")
_reset_speech_state()
speech._gpu_status = False
real_cls = _install_fake_whisper(fail_transcribe_on_cuda=False)
try:
    model = speech._get_model("small")
finally:
    _restore_whisper(real_cls)

check("устройство — cpu", model.device, "cpu")
check("compute_type по умолчанию для cpu — int8", model.compute_type, "int8")
check("на cpu smoke-test не нужен — не тратим время на него",
      model.transcribe_calls, 0)


print()
print("_get_model: cuBLAS ломается только на transcribe() — критичный сценарий")
# Ровно то, что показал реальный прогон на живом железе: WhisperModel(device=
# "cuda") создаётся без единой ошибки, а cublas64_12.dll всплывает только на
# первом реальном transcribe(). Без smoke-теста внутри _get_model эта ошибка
# долетела бы до клиента (get_speech_segments) на настоящем клипе, а не здесь,
# при загрузке, где её ещё можно тихо обойти.
_reset_speech_state()
speech._gpu_status = True
real_cls = _install_fake_whisper(fail_transcribe_on_cuda=True)
try:
    model = speech._get_model("small")
finally:
    _restore_whisper(real_cls)

check_true("после провала GPU модель — рабочая CPU-модель, не сломанная CUDA",
           model.device == "cpu" and not model.fail_transcribe,
           f"(получено device={model.device}, fail_transcribe={model.fail_transcribe})")
check("и это отражается в глобальном статусе GPU",
      speech._gpu_status, False)


print()
print("_get_model: после одного провала GPU больше не пробуется для "
      "следующего клипа/модели в этом же процессе")
# _gpu_status уже False после предыдущего блока — следующий вызов ДОЛЖЕН
# сразу пойти на CPU, а не повторно ловить cublas-ошибку на каждом клипе.
real_cls = _install_fake_whisper(fail_transcribe_on_cuda=True)
try:
    model2 = speech._get_model("base")  # другой model_size — не переиспользует кэш
finally:
    _restore_whisper(real_cls)

check("второй раз сразу cpu, без повторной попытки cuda", model2.device, "cpu")


print()
print("_get_model: явный device/compute_type всегда побеждает авто-выбор")
_reset_speech_state()
speech._gpu_status = True
real_cls = _install_fake_whisper(fail_transcribe_on_cuda=False)
try:
    model = speech._get_model("small", device="cpu", compute_type="int8")
finally:
    _restore_whisper(real_cls)

check("явный cpu уважается, даже когда GPU видна", model.device, "cpu")


print()
print("_add_nvidia_dll_dirs: reads namespace packages via __path__, not __file__")
# nvidia-cublas-cu12/nvidia-cudnn-cu12 install as a PEP 420 namespace package
# (no __init__.py) — __file__ is None for exactly that reason. A first
# version of this used __file__ and silently found nothing (a bare `except
# Exception: pass` swallowed the TypeError), so GPU transcription never
# actually got the DLL directories it needed even with the packages
# installed. Real hardware (see commit history) caught this; this test
# pins it down without needing the real packages on disk.


class FakeNamespacePackage:
    __file__ = None  # what a real PEP 420 namespace package looks like

    def __init__(self, path_dirs):
        self.__path__ = path_dirs


import tempfile

with tempfile.TemporaryDirectory() as tmp:
    cublas_bin = os.path.join(tmp, "cublas", "bin")
    cudnn_bin = os.path.join(tmp, "cudnn", "bin")
    os.makedirs(cublas_bin)
    os.makedirs(cudnn_bin)

    fake_nvidia = FakeNamespacePackage([tmp])
    real_nvidia_module = sys.modules.get("nvidia")
    sys.modules["nvidia"] = fake_nvidia
    speech._dll_dirs_added = False
    real_path = os.environ.get("PATH", "")
    try:
        speech._add_nvidia_dll_dirs()
        path_after = os.environ.get("PATH", "")
    finally:
        os.environ["PATH"] = real_path
        speech._dll_dirs_added = False
        if real_nvidia_module is not None:
            sys.modules["nvidia"] = real_nvidia_module
        else:
            del sys.modules["nvidia"]

check_true("cublas bin dir added to PATH", cublas_bin in path_after,
           f"(искали {cublas_bin!r})")
check_true("cudnn bin dir added to PATH", cudnn_bin in path_after,
           f"(искали {cudnn_bin!r})")


print()
print("фоновая загрузка модели и первый клип грузят её один раз, а не два")
import threading  # noqa: E402
import time  # noqa: E402

loads = []


def slow_load(key, model_size, device, compute_type):
    loads.append(key)
    time.sleep(0.2)
    speech._model_cache[key] = f"model-{len(loads)}"
    return speech._model_cache[key]


saved_load, saved_gpu = speech._load_model, speech._gpu_status
speech._load_model, speech._gpu_status = slow_load, False
speech._model_cache.clear()
try:
    bg = threading.Thread(target=speech.preload, args=("tiny",))
    bg.start()
    time.sleep(0.05)                       # фоновая загрузка уже идёт
    got = speech._get_model("tiny")        # а первый клип уже просит модель
    bg.join()
finally:
    speech._load_model, speech._gpu_status = saved_load, saved_gpu
    speech._model_cache.clear()
check("одна загрузка", len(loads), 1)
check("первый клип получил ту же модель", got, "model-1")


print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
