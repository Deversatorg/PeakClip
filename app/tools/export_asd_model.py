"""Разовый экспорт Light-ASD в ONNX — тот, которым получена модель в bin/models.

Готовая модель уже лежит в репозитории (bin/models/active_speaker_light_asd.onnx),
и запускать это не нужно. Скрипт хранится, чтобы модель можно было ПЕРЕСОБРАТЬ:
взять другие веса, обновиться на новую версию Light-ASD, проверить, что файл в
репозитории действительно получен из объявленного источника.

    py -m pip install torch --index-url https://download.pytorch.org/whl/cpu
    py -m pip install onnx
    git clone --depth 1 https://github.com/Junhua-Liao/Light-ASD
    py tools/export_asd_model.py Light-ASD/weight/finetuning_TalkSet.model         bin/models/active_speaker_light_asd.onnx

torch нужен ТОЛЬКО здесь и весит около 200 МБ — после экспорта его можно
удалить. Для работы достаточно onnxruntime, он на порядок легче.

Веса: Light-ASD (CVPR 2023, лицензия MIT, https://github.com/Junhua-Liao/Light-ASD).
Взята версия finetuning_TalkSet: на нашем эталоне она заметно точнее
pretrain_AVA_CVPR, обученной только на киноматериале.

Классифицирующая голова лежит не в модели, а в loss.lossAV (Linear(128, 2)),
поэтому экспортируется обёртка: энкодеры + GRU + эта голова + softmax. На выходе
одно число на кадр — вероятность того, что этот человек сейчас говорит.
"""
import os
import sys

# Исходники Light-ASD ожидаются рядом со скриптом или в текущей папке — путь
# можно задать переменной LIGHT_ASD_REPO.
REPO = os.environ.get("LIGHT_ASD_REPO") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "Light-ASD")
if not os.path.isdir(REPO):
    REPO = os.path.abspath("Light-ASD")
sys.path.insert(0, REPO)

import torch
import torch.nn as nn

from loss import lossAV
from model.Model import ASD_Model


class ASDForExport(nn.Module):
    """Всё, что нужно для предсказания, одним куском.

    Оригинальный ASD.py собирает модель через .cuda() и держит голову в объекте
    функции потерь — для обучения это нормально, для экспорта надо собрать руками.
    """

    def __init__(self):
        super().__init__()
        self.model = ASD_Model()
        self.head = lossAV().FC

    def forward(self, audio, visual):
        a = self.model.forward_audio_frontend(audio)     # (1, T, 128)
        v = self.model.forward_visual_frontend(visual)   # (1, T, 128)
        av = self.model.forward_audio_visual_backend(a, v)   # (T, 128)
        logits = self.head(av)                            # (T, 2)
        return torch.softmax(logits, dim=-1)[:, 1]        # (T,)


def load(weight_path):
    net = ASDForExport()
    state = torch.load(weight_path, map_location="cpu", weights_only=True)
    target = net.state_dict()
    loaded = skipped = 0
    for name, param in state.items():
        key = name.replace("module.", "")
        # Голова в чекпойнте лежит под именем lossAV.FC.*, у нас — head.*
        key = key.replace("lossAV.FC.", "head.")
        if key not in target:
            skipped += 1
            continue
        if target[key].shape != param.shape:
            print(f"  размер не совпал: {key} {tuple(target[key].shape)} против {tuple(param.shape)}")
            skipped += 1
            continue
        target[key] = param
        loaded += 1
    net.load_state_dict(target)
    net.eval()
    print(f"  весов загружено {loaded}, пропущено {skipped} "
          f"(пропущенные — это lossV, вторая голова, при выводе не нужна)")
    return net


def flatten_pools(module):
    """MaxPool3d, работающий на четырёхмерном тензоре, -> равнозначный MaxPool2d.

    В звуковом энкодере стоят MaxPool3d с ядром вида (1, k, k), а на вход им
    приходит тензор (B, C, 13, T) — четырёхмерный. (В зрительной ветви вход
    пятимерный, там такой замены делать нельзя — проверено, падает.) PyTorch такое допускает
    (считает его неупакованным пятимерным), а экспортёр ONNX выдаёт узел с
    атрибутом dilations неверной длины, и onnxruntime отказывается его грузить.

    Первая размерность ядра всегда единица, то есть по ней пулинга нет вовсе.
    Значит операция ровно равна двумерному пулингу по двум последним осям —
    это и подставляется. Равнозначность не предполагается, а проверяется
    сравнением выходов до и после замены.
    """
    replaced = 0
    for name, child in list(module.named_children()):
        if isinstance(child, nn.MaxPool3d):
            k, st, pad = child.kernel_size, child.stride, child.padding
            k = (k, k, k) if isinstance(k, int) else tuple(k)
            st = (st, st, st) if isinstance(st, int) else tuple(st)
            pad = (pad, pad, pad) if isinstance(pad, int) else tuple(pad)
            if k[0] != 1:
                continue                      # по глубине пулинг есть — не наш случай
            setattr(module, name, nn.MaxPool2d(kernel_size=k[1:], stride=st[1:],
                                               padding=pad[1:]))
            replaced += 1
        else:
            replaced += flatten_pools(child)
    return replaced


def export(weight_path, out_path):
    net = load(weight_path)
    frames = 25                     # секунда видео при 25 к/с
    audio = torch.randn(1, frames * 4, 13)     # MFCC: 100 отсчётов в секунду
    visual = torch.randn(1, frames, 112, 112)  # центральный вырез лица

    with torch.no_grad():
        reference = net(audio, visual)
    print(f"  проверка до экспорта: выход {tuple(reference.shape)}, "
          f"диапазон {reference.min():.3f}..{reference.max():.3f}")

    # Только звуковая ветвь: у зрительной вход честно пятимерный (кадры —
    # отдельная ось), и MaxPool3d там на своём месте.
    swapped = flatten_pools(net.model.audioEncoder)
    with torch.no_grad():
        after = net(audio, visual)
    drift = (reference - after).abs().max().item()
    print(f"  пулингов заменено: {swapped}, расхождение выхода: {drift:.2e}")
    if drift > 1e-6:
        raise SystemExit("замена пулинга изменила результат — экспорт прерван")

    torch.onnx.export(
        net, (audio, visual), out_path,
        input_names=["audio", "visual"], output_names=["score"],
        # Длина клипа заранее не известна, поэтому ось времени динамическая.
        dynamic_axes={"audio": {1: "audio_len"},
                      "visual": {1: "frames"},
                      "score": {0: "frames"}},
        opset_version=17,
        # dynamo=False — прежний экспортёр через TorchScript. Новый (по
        # умолчанию в torch 2.14) требует пакета onnxscript, а он здесь не
        # нужен: модель простая, старый путь с ней справляется.
        dynamo=False,
    )
    print(f"  записано: {out_path} ({os.path.getsize(out_path) / 1e6:.1f} МБ)")
    return reference


if __name__ == "__main__":
    weight = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        REPO, "weight", "finetuning_TalkSet.model")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        os.path.basename(weight).replace(".model", ".onnx"))
    print(f"Экспорт {os.path.basename(weight)}:")
    export(weight, out)
