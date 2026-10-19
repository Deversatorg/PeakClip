"""Оценки беты в обучении ранжировщика: train_ranker.py --beta-labels.

Выгрузка беты (python -m jobs.beta_export — строки снимка с label_source=beta)
дописывается в снимок эксперимента после лабораторной разметки. На своей
временной лабораторной SQLite и маленьком CSV беты в формате выгрузки:

- без флага беты нет: снимок — байт в байт выгрузка лаборатории, поля отчёта
  прежние, модель регистрируется, как раньше;
- с флагом бета учит фолды leave-one-VOD-out и итоговую модель, но в оценку не
  идёт: в OOF-предсказаниях и по записям — только лаборатория;
- отложенные записи (роль test, DEFAULT_EVALUATION_VOD_IDS) отрезаны;
- на моменте с лабораторной оценкой остаётся лабораторная;
- бета не тянет за собой другие слабые источники (include_sources);
- реестр модели не трогается ни экспериментом, ни набором ablation;
- счёт строк беты — в report.json, report.md и выводе команды.

Учит настоящий LightGBM (requirements-ml.txt, есть в образе peakclip-app:dev);
без него тест пропускается.

    py tests/test_beta_training.py
"""
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "src"))

import config  # noqa: F401,E402 — UTF-8 в консоли Windows
import ml_training  # noqa: E402
from jobs import beta_export  # noqa: E402
from ml_features import MEDIA_FEATURES  # noqa: E402
from storage import LABEL_SCHEMA_VERSION, PeakclipStore  # noqa: E402

if ml_training.lgb is None:
    print("пропущено: нет lightgbm (pip install -r requirements-ml.txt)")
    sys.exit(0)

failures = []


def check(name, got, expected):
    if got == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: получено {got!r}, ожидалось {expected!r}")
        failures.append(name)


# --- лабораторная база -------------------------------------------------------
# 5 записей × 11 моментов = 55 оценок: порог --experimental (50 / 5) проходится
# без подмены констант, поэтому и команду можно запустить как есть.
LAB_VODS = ["101", "102", "103", "104", "105"]
GRADES = [3, 2, 1, 0, 0, 2, 1, 0, 3, 0, 1]
HELD_OUT_DEFAULT = ml_training.DEFAULT_EVALUATION_VOD_IDS[0]
# Поля dataset в report.json до флага: без него их набор не меняется.
DATASET_FIELDS = [
    "snapshot_rows", "skipped", "comparison_excluded", "weak_excluded",
    "evaluation_excluded", "protected_excluded", "invalid_excluded",
    "duplicate_labels_replaced", "platform", "other_platform_excluded",
    "binary_labels", "manual_binary_labels", "manual_graded_labels", "weak_labels",
    "approve", "reject", "vods", "vod_ids", "evaluation_vod_ids",
    "validation_vod_ids", "test_vod_ids", "sha256", "path",
]


def chat(candidate_id, rank):
    """Момент Twitch: признаки чата и звука (звук нужен media-набору ablation)."""
    seconds = 600 + 40 * rank
    return {"candidate_id": candidate_id, "time": f"0:{seconds // 60:02d}:{seconds % 60:02d}",
            "event_seconds": seconds, "clip_start": seconds - 10, "clip_end": seconds + 20,
            "raw_score": 12.0 - rank, "z_score": 3.0 - rank / 10, "rank_score": 1.0 / rank,
            "rank_percentile": 1.0 - rank / 12, "coverage": 0.9, "local_baseline": 1.0,
            "unique_chatters": 40 - rank, "reaction_users": 20 - rank,
            "reaction_share": 0.5 + rank / 100, "signal_mode": "early",
            "acoustic": {name: float(rank + index) for index, name in enumerate(MEDIA_FEATURES)}}


def make_lab(path):
    store = PeakclipStore(path)
    for vod_id in LAB_VODS:
        run_id = f"train-{vod_id}"
        store.start_run(run_id, run_id, vod_id,
                        {"mode": "training", "platform": "twitch",
                         "label_schema_version": LABEL_SCHEMA_VERSION},
                        "training-active-selection-v1")
        items = [chat(f"c{rank}", rank) for rank in range(1, len(GRADES) + 1)]
        store.save_candidates(run_id, items, [item["candidate_id"] for item in items], [])
        store.save_training_annotations(run_id, [{"candidate_id": f"c{rank}", "relevance": grade}
                                                 for rank, grade in enumerate(GRADES, 1)])
    store.mark_vod_role("909", "test", "отложенная запись")
    return store


# --- выгрузка беты -----------------------------------------------------------
def beta_row(vod_id, candidate_id, relevance, rank=1, status="graded", platform="twitch",
             source=beta_export.BETA_SOURCE, weight=1.0):
    """Строка выгрузки беты — колонки и значения как у jobs.beta_export."""
    if platform == "youtube":
        features = {"candidate_id": candidate_id, "time": "0:01:40", "event_seconds": 100,
                    "clip_start": 94, "clip_end": 124, "replay_source": "heatmap",
                    "replay": {"value": 0.8, "value_percentile": 0.9, "z": 2.0}}
    else:
        features = chat(candidate_id, rank)
    row = dict.fromkeys(beta_export.FIELDS, "")
    row.update({
        "run_id": f"svc-{vod_id}", "vod_id": vod_id,
        "algorithm_version": "contextual-reranker-v1",
        "run_params_json": json.dumps({"platform": platform, "reranker": "off"}),
        "candidate_id": candidate_id, "baseline_rank": rank, "label_source": source,
        "relevance": "" if relevance is None else relevance,
        "label": "" if relevance is None else relevance,
        "verdict": "skip" if relevance is None else "approve" if relevance >= 2 else "reject",
        "review_status": status, "moment_types_json": "[]", "issue_tags_json": "[]",
        "known_viral": 0, "start_delta": 0.0, "end_delta": 0.0, "sample_weight": weight,
        "label_schema_version": beta_export.LABEL_SCHEMA, "signal_mode": "early",
        "features_json": json.dumps(features, ensure_ascii=False), "scores_json": "{}",
        "job_id": str(uuid.uuid4()), "evidence_json": json.dumps({"people": 1}),
    })
    return row


BETA = [
    beta_row("101", "b1", 2, rank=12),             # новый момент размеченной записи
    beta_row("150", "b1", 2, rank=1),              # запись только беты: фолда у неё нет
    beta_row("150", "b2", 0, rank=2),
    beta_row("909", "b1", 2),                      # роль test — отложена
    beta_row(HELD_OUT_DEFAULT, "b1", 0),           # отложена по умолчанию
    beta_row("102", "c1", 0),                      # у лаборатории здесь 3
    beta_row("103", "b9", None, status="invalid"),  # оценка не про момент
    beta_row("yt9", "yt9-youtube-0", 2, platform="youtube"),
]
# Как в выгрузке с --with-lab: ручная строка рядом с бетой. У лаборатории — 2.
WITH_LAB = dict(beta_row("104", "c2", 3, rank=2, source="training"),
                label_schema_version=LABEL_SCHEMA_VERSION)
USED = {("101", "b1"), ("150", "b1"), ("150", "b2")}


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


real_fit = ml_training._fit_ranker


def experiment(store, output_root, **kwargs):
    """run_experiment (chat/early) и что ушло в каждое обучение: фолды по
    порядку записей, последней — итоговая модель."""
    fits = []

    def spy(rows, seed, numeric_names=None, include_text=False):
        fits.append([(row["vod_id"], row["candidate_id"], row["label_source"], row["label"])
                     for row in rows])
        return real_fit(rows, seed, numeric_names=numeric_names, include_text=include_text)

    with mock.patch.object(ml_training, "_fit_ranker", side_effect=spy):
        result = ml_training.run_experiment(store=store, output_root=output_root, seed=7,
                                            experimental=True, feature_set="chat",
                                            signal_mode="early", **kwargs)
    return result, fits


def beta_keys(fit):
    return {(vod_id, candidate_id) for vod_id, candidate_id, source, _ in fit
            if source == "beta"}


work = tempfile.mkdtemp(prefix="beta-training-")
try:
    cache = os.path.join(work, "cache")  # для команды — PEAKCLIP_CACHE_DIR
    os.makedirs(cache)
    store = make_lab(os.path.join(cache, "peakclip.sqlite3"))
    beta_path = os.path.join(work, "beta_labels.csv")
    beta_export.write(beta_path, BETA + [WITH_LAB])

    print("загрузчик: у беты свой переключатель")
    sources_path = os.path.join(work, "sources.csv")
    beta_export.write(sources_path, [beta_row("101", "c3", 1, source="training"),
                                     beta_row("150", "b1", 2),
                                     beta_row("150", "b3", 1, source="twitch_clips", weight=0.2)])
    loaded, audit = ml_training.load_labeled_rows(sources_path)
    check("по умолчанию — только ручная правда, счёта по источникам нет",
          ([row["label_source"] for row in loaded], audit["weak_excluded"], "sources" in audit),
          (["training"], 2, False))
    loaded, audit = ml_training.load_labeled_rows(sources_path, include_sources={"beta"})
    check("include_sources={beta}: бета — да, Twitch weak labels — нет",
          (sorted(row["label_source"] for row in loaded), audit["weak_excluded"]),
          (["beta", "training"], 1))
    check("счёт по бете", audit["sources"], {"beta": {
        "rows": 1, "evaluation_excluded": 0, "lab_preferred": 0, "duplicates_replaced": 0,
        "invalid_excluded": 0, "used": 1, "skipped": 0}})
    loaded, _ = ml_training.load_labeled_rows(sources_path, include_weak=True)
    check("include_weak, как и раньше, берёт все слабые источники",
          sorted(row["label_source"] for row in loaded), ["beta", "training", "twitch_clips"])
    try:
        ml_training.load_labeled_rows(sources_path, include_sources={"training"})
        refused = False
    except ValueError:
        refused = True
    check("include_sources — только слабые источники", refused, True)
    order_path = os.path.join(work, "order.csv")
    beta_export.write(order_path, [beta_row("102", "c1", 0),
                                   beta_row("102", "c1", 3, source="training")])
    loaded, audit = ml_training.load_labeled_rows(order_path, include_sources={"beta"})
    check("бета раньше лаборатории в файле — всё равно уступает",
          ([(row["label_source"], row["label"]) for row in loaded],
           audit["sources"]["beta"]["lab_preferred"]),
          ([("training", 3)], 1))

    print()
    print("эксперимент без флага — как раньше")
    experiments = os.path.join(work, "single", "ml", "experiments")
    registry = os.path.join(work, "single", "ml", "model_registry.json")
    plain, plain_fits = experiment(store, experiments)
    plain_report = plain["report"]
    lab_snapshot = os.path.join(work, "lab.csv")
    store.export_graded_csv(lab_snapshot)
    lab_bytes = read_bytes(lab_snapshot)
    check("снимок — байт в байт выгрузка лаборатории",
          read_bytes(os.path.join(plain["experiment_dir"], "dataset.csv")) == lab_bytes, True)
    check("беты нет ни в одном обучении", [beta_keys(fit) for fit in plain_fits],
          [set()] * len(plain_fits))
    check("поля dataset в report.json — прежние", sorted(plain_report["dataset"]),
          sorted(DATASET_FIELDS))
    check("модель регистрируется, как раньше", read_json(registry)["active_experiment_id"],
          plain_report["experiment_id"])

    print()
    print("эксперимент с --beta-labels")
    registry_before = read_bytes(registry)
    result, fits = experiment(store, experiments, beta_labels=beta_path)
    report = result["report"]
    snapshot = read_bytes(os.path.join(result["experiment_dir"], "dataset.csv"))
    check("снимок начинается с выгрузки лаборатории байт в байт",
          snapshot.startswith(lab_bytes), True)
    header = next(csv.reader(io.StringIO(lab_bytes.decode("utf-8-sig"))))
    tail = list(csv.DictReader(io.StringIO(snapshot[len(lab_bytes):].decode("utf-8"), newline=""),
                               fieldnames=header))
    check("дописана бета, и только она — колонками снимка",
          ([(row["vod_id"], row["candidate_id"], row["label_source"]) for row in tail],
           all(None not in row for row in tail)),
          ([(row["vod_id"], row["candidate_id"], "beta") for row in BETA], True))

    folds = report["folds"]
    check("фолды — по записям с лабораторной разметкой",
          [fold["held_out_vod"] for fold in folds], LAB_VODS)
    check("бета учит каждый фолд, кроме строк записи, которую он проверяет",
          [beta_keys(fit) for fit in fits[:-1]],
          [{key for key in USED if key[0] != fold["held_out_vod"]} for fold in folds])
    check("итоговая модель учится на всей взятой бете", beta_keys(fits[-1]), USED)
    check("в обучении фолда прибавилась бета, проверка фолда — те же строки",
          [(fold["train_rows"] - old["train_rows"], fold["test_rows"])
           for fold, old in zip(folds, plain_report["folds"], strict=True)],
          [(len({key for key in USED if key[0] != fold["held_out_vod"]}), old["test_rows"])
           for fold, old in zip(folds, plain_report["folds"], strict=True)])
    oof = read_rows(os.path.join(result["experiment_dir"], "oof_predictions.csv"))
    check("в оценке только лаборатория", (sorted({row["label_source"] for row in oof}), len(oof)),
          (["training"], len(LAB_VODS) * len(GRADES)))
    check("записи только беты в оценке нет", sorted(report["metrics"]["per_vod"]), LAB_VODS)
    check("оценка на тех же строках, что без беты",
          (report["dataset"]["manual_binary_labels"], report["metrics"]["macro"]["baseline"],
           report["metrics"]["macro"]["heuristic"]),
          (plain_report["dataset"]["manual_binary_labels"],
           plain_report["metrics"]["macro"]["baseline"],
           plain_report["metrics"]["macro"]["heuristic"]))

    trained = {(vod_id, candidate_id) for fit in fits for vod_id, candidate_id, _, _ in fit}
    check("отложенные записи не попали ни в одно обучение",
          {key for key in trained if key[0] in {"909", HELD_OUT_DEFAULT}}, set())
    check("момент с лабораторной оценкой: одна строка, оценка лаборатории",
          [(source, label) for vod_id, candidate_id, source, label in fits[-1]
           if (vod_id, candidate_id) == ("102", "c1")], [("training", 3)])
    check("ручная строка из файла беты не подменила базу обучения",
          [(source, label) for vod_id, candidate_id, source, label in fits[-1]
           if (vod_id, candidate_id) == ("104", "c2")], [("training", 2)])
    check("invalid и YouTube в chat-модель не попали",
          trained & {("103", "b9"), ("yt9", "yt9-youtube-0")}, set())

    beta = report["dataset"]["beta"]
    counts = {"rows": 8, "used": 3, "evaluation_excluded": 2, "lab_preferred": 1,
              "invalid_excluded": 1, "other_platform_excluded": 1, "duplicates_replaced": 0,
              "skipped": 0}
    check("report.json: счёт строк беты", {key: beta[key] for key in counts}, counts)
    check("счёт сходится: каждая строка беты где-то учтена",
          sum(beta[key] for key in counts if key != "rows"), beta["rows"])
    check("report.json: ручные строки файла не дописаны и посчитаны",
          beta["other_sources_skipped"], {"training": 1})
    check("report.json: файл беты — путь и SHA-256", (beta["path"], beta["sha256"]),
          (os.path.abspath(beta_path), hashlib.sha256(read_bytes(beta_path)).hexdigest()))
    check("бета — слабые строки отчёта", (report["dataset"]["weak_labels"],
                                          "sources" in report["dataset"]), (3, False))
    with open(os.path.join(result["experiment_dir"], "report.md"), encoding="utf-8") as handle:
        markdown = handle.read()
    check("report.md называет бету",
          "Beta labels (training folds only, never evaluated): 3 of 8 used" in markdown, True)
    check("реестр модели не тронут", read_bytes(registry) == registry_before, True)

    print()
    print("не тот файл беты — отказ до папки эксперимента")
    before = sorted(os.listdir(experiments))
    for name, path in (("выгрузка лаборатории — строк беты нет", lab_snapshot),
                       ("OOF-предсказания — не те колонки",
                        os.path.join(result["experiment_dir"], "oof_predictions.csv"))):
        try:
            experiment(store, experiments, beta_labels=path)
            refused = False
        except ValueError:
            refused = True
        check(name, refused, True)
    check("папок экспериментов не прибавилось", sorted(os.listdir(experiments)), before)

    print()
    print("набор ablation")
    suite_root = os.path.join(work, "suite", "ml", "experiments")
    suite_registry = os.path.join(work, "suite", "ml", "model_registry.json")
    plain_suite = ml_training.run_ablation_suite(store=store, output_root=suite_root, seed=7,
                                                 modes=("early",))
    check("без беты: сводка ablation_suite.json и реестр, как раньше",
          (os.path.basename(plain_suite["suite_path"]),
           read_json(suite_registry)["active_experiment_id"]),
          ("ablation_suite.json", plain_suite["suite"]["selected_models"]["early"]))
    registry_before = read_bytes(suite_registry)
    summary_before = read_bytes(plain_suite["suite_path"])
    beta_suite = ml_training.run_ablation_suite(store=store, output_root=suite_root, seed=7,
                                                modes=("early",), beta_labels=beta_path)
    check("с бетой: своя сводка", os.path.basename(beta_suite["suite_path"]),
          "ablation_suite.beta.json")
    check("с бетой: реестр и сводка прежнего набора не тронуты",
          (read_bytes(suite_registry) == registry_before,
           read_bytes(plain_suite["suite_path"]) == summary_before), (True, True))
    check("бета — в каждом эксперименте набора",
          {key: value["report"]["dataset"]["beta"]["used"]
           for key, value in beta_suite["results"].items()},
          {"chat:early": 3, "media:early": 3})
    check("сводка и отчёт выбранной модели говорят, что она не зарегистрирована",
          (beta_suite["suite"]["registered"], beta_suite["suite"]["beta_labels"],
           read_json(os.path.join(beta_suite["results"]["media:early"]["experiment_dir"],
                                  "report.json"))["decision"].endswith(
               "Not registered: the active model is unchanged.")),
          (False, os.path.abspath(beta_path), True))
    check("без признаков Twitch Clips clips и combined пропущены, как и без беты",
          (sorted(beta_suite["suite"]["skipped"]), sorted(plain_suite["suite"]["skipped"])),
          (["clips:early", "combined:early"], ["clips:early", "combined:early"]))

    print()
    print("команда train_ranker.py")

    def command(*argv):
        done = subprocess.run(
            [sys.executable, "train_ranker.py", *argv], cwd=APP,
            env=dict(os.environ, PEAKCLIP_CACHE_DIR=cache, PYTHONIOENCODING="utf-8"),
            capture_output=True, text=True, encoding="utf-8", errors="replace")
        return done.returncode, done.stdout + done.stderr

    code, text_ = command("--experimental", "--feature-set", "chat", "--signal-mode", "early",
                          "--beta-labels", beta_path)
    check("с --beta-labels — ответ 0", code, 0)
    if code:
        print(text_)
    for line in ("Бета: строк 8, в обучении 3; отрезано по отложенным записям 2, "
                 "уступило лабораторной оценке 1, invalid 1, другая площадка 1",
                 "  строки не беты из файла не дописаны (training 1): ручная разметка "
                 "берётся из базы обучения",
                 "Модель не зарегистрирована: реестр и активная модель не менялись."):
        check(f"напечатано: {line.strip()[:48]}…", line in text_.splitlines(), True)
    check("реестра в cache не появилось",
          os.path.exists(os.path.join(cache, "ml", "model_registry.json")), False)
    code, text_ = command("--graded-v3", "--beta-labels", beta_path)
    check("с --graded-v3 — отказ", (code, "graded-v3 бету не берёт" in text_), (2, True))
    code, text_ = command("--experimental", "--beta-labels", os.path.join(work, "nope.csv"))
    check("нет файла — отказ до обучения", (code, "нет файла" in text_), (2, True))
finally:
    shutil.rmtree(work, ignore_errors=True)

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("all checks passed")
