"""Оценки закрытой беты → обучающий набор ранжировщика моментов.

Бета пишет в Postgres, что человек сказал о клипе — «беру / так себе / мимо»
с причинами (clip_ratings), — и что он с ним сделал: скачал, удалил
(clip_events). Обучение этого не читает: train_ranker.py (ml_training) учится
на снимке лабораторной SQLite — storage.export_graded_csv, строка на момент:
признаки кандидата и оценка 0–3. Здесь мост между ними: оценка находит свой
момент в лабораторной базе (candidate_runs.job_id — прогон, candidates.
candidate_id — момент) и становится строкой того же снимка. Переобучения и
замены модели здесь нет: только файл.

    docker compose exec peakclip python -m jobs.beta_export                    # дев-стек
    docker compose -f docker-compose.prod.yml exec api python -m jobs.beta_export
    py -m jobs.beta_export --lab-db cache/peakclip.sqlite3    # хост, из каталога app
    ... --output cache/ml/beta.csv --take 3 --download-weight 0
    ... --with-lab                             # осознанно смешать с ручной разметкой

Где лабораторная база. Её пишет воркер: пайплайн кладёт прогон и всех
кандидатов в CACHE_DIR/peakclip.sqlite3 (src/pipeline.py, при любом режиме).
cache у веб-процесса, воркеров и уборщика общий — папка app/cache хоста в
docker-compose.yml и том peakclip_cache в docker-compose.prod.yml, — поэтому
команда идёт в контейнере приложения. На хосте config по умолчанию берёт
старую phase0/cache, если она есть, а прогонов сервиса там нет — тогда нужен
--lab-db app/cache/peakclip.sqlite3. База открывается только на чтение: на
месте ненайденной не появится новая пустая, а воркеру никто не мешает. Нет
базы или в ней нет ни одного прогона сервиса — команда так и говорит и файла
не пишет: выгрузка из пустоты выглядела бы как «оценок нет».

Отдельный источник. У строк беты label_source=beta. Загрузчик обучения
(ml_training.load_labeled_rows) считает ручной правдой только training,
validation, test и comparison; остальное для него — слабая разметка: берётся
лишь с include_weak=True, в проверку на отложенной записи не идёт и уступает
момент, у которого есть лабораторная оценка. По умолчанию в файле только
бета. --with-lab кладёт рядом ручную разметку лаборатории (её собственной
выгрузкой) — смешивание решается флагом, а не умолчанием, и бета в общем
файле остаётся beta.

Слово → метка (шкала лаборатории 0–3, docs/ACTIVE_TRAINING.md):

    беру      → 2  «Хороший: оставил бы для публикации»   --take
    так себе  → 1  «Слабый: интересное есть, клип слабый»  --meh
    мимо      → 0  «Мимо: нечего публиковать»              --miss

3 («один из лучших») по умолчанию не ставится: бета этого не спрашивает.

Причины. Ранжировщик выбирает МОМЕНТ, а обрезанные начало и конец, кадр 9:16,
субтитры и название — про изготовление клипа (--production-reasons).
«Так себе» или «мимо», у которых все причины такие, о моменте ничего не
говорят: строка пишется review_status=invalid, как «Invalid» лаборатории, —
остаётся для разбора, а загрузчик её пропускает. Есть «не тот момент» или
причин нет вовсе — слово берётся как есть; у «беру» причины метку не меняют.

Веса (sample_weight; у лаборатории 1.0 — оценка 0–3, 0.5 — старая бинарная,
0.2 — автоматическая по Twitch Clips):

    оценка   --rating-weight 1.0    слово человека весит как оценка лаборатории
    скачал   --download-weight 0.5  метка «беру»: скачал — значит взял
    удалил   --delete-weight 0.2    метка «мимо»: удаляют и просто для уборки

Слово сильнее действий: при оценке сигналы метку не меняют, а расхождения
(«мимо», но скачал; «беру», но удалил, не скачав) считаются и печатаются. Без
оценки решает скачивание и только без него — удаление: скачал и удалил — это
уборка после того, как взял. Вес 0 выключает свой вид, и решает следующий.

Один момент — одна строка. Загрузчик всё равно оставит на пару «запись +
момент» одну строку, а от остальных — только счётчик в аудите, поэтому
мнения сводятся здесь. От человека — один голос: его последняя оценка, иначе
сигнал. Голоса нескольких людей — средняя метка с их весами, округлённая к
ближайшей (половина — вверх); вес строки — самый сильный голос. Признаки — из
последнего прогона с этим моментом. Номер момента у YouTube позиционный
({vod}-youtube-{i}), и в другом прогоне той же записи под ним бывает другой
момент: такие голоса не сливаются, а считаются.

Что не легло на признаки, считается и печатается по причинам: прогона нет в
лабораторной базе, момента нет среди кандидатов прогона (дорезка из
расширенного пула), у клипа нет момента, YouTube без карты перемоток (главы и
ровная сетка — признаков у них нет, лаборатория их тоже не берёт). Оценки и
сигналы людей, удаливших аккаунт, не выгружаются — тоже со счётом.
"""
import argparse
import csv
import json
import math
import os
import pathlib
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from config import CACHE_DIR  # noqa: E402
from models.clip_feedback import REASONS, VERDICTS  # noqa: E402
from settings import settings  # noqa: E402
from storage import PeakclipStore  # noqa: E402

BETA_SOURCE = "beta"
LABEL_SCHEMA = "beta-verdict-v1"
DEFAULT_LABELS = {"take": 2, "meh": 1, "miss": 0}
PRODUCTION_REASONS = frozenset({"cut_start", "cut_end", "bad_frame", "subtitles", "title"})

# Колонки снимка обучения — ровно как у storage.export_graded_csv: строки
# беты должны читаться тем же загрузчиком. Тест сверяет список с заголовком
# лабораторной выгрузки, чтобы они не разошлись молча.
GRADED_FIELDS = [
    "run_id", "vod_id", "algorithm_version", "model", "prompt_version",
    "run_params_json", "candidate_id", "baseline_rank", "rerank_rank",
    "streamer_id", "label_source", "relevance", "label", "verdict",
    "review_status", "moment_types_json", "issue_tags_json", "known_viral",
    "external_url", "start_delta", "end_delta", "note", "sample_weight",
    "label_schema_version", "created_at", "updated_at", "signal_mode",
    "transcript_text", "media_status", "features_json", "scores_json",
]
# Свои колонки — в конце: загрузчик лишние пропускает, а разбору они нужны.
FIELDS = [*GRADED_FIELDS, "job_id", "evidence_json"]

# Почему голос не лёг на признаки — в порядке печати.
LOST = {
    "gone": "аккаунт удалён",
    "no_run": "прогона нет в лабораторной базе",
    "no_candidate": "момента нет среди кандидатов прогона",
    "no_moment": "у клипа нет момента",
    "no_replay": "YouTube без карты перемоток",
}
PROTECTED_ROLES = ("validation", "evaluation", "test", "excluded")


@dataclass(frozen=True)
class Options:
    """Как слова и действия становятся метками — см. docstring модуля."""
    labels: dict = field(default_factory=lambda: dict(DEFAULT_LABELS))
    rating_weight: float = 1.0
    download_weight: float = 0.5
    delete_weight: float = 0.2
    production_reasons: frozenset = PRODUCTION_REASONS


@dataclass
class Report:
    """Что было в Postgres, что легло на признаки, а что и почему — нет."""
    source: Counter = field(default_factory=Counter)  # оценки, скачивания, удаления
    lost: Counter = field(default_factory=Counter)  # (причина, оценка|сигнал) → голосов
    lost_jobs: list = field(default_factory=list)  # прогоны, которых нет в базе
    matched: int = 0
    conflicts: int = 0
    switched_off: int = 0
    merged: int = 0
    clashes: int = 0
    rows: Counter = field(default_factory=Counter)  # по чему строка получила метку
    features: Counter = field(default_factory=Counter)
    roles: Counter = field(default_factory=Counter)


def _job_key(value):
    """Прогон как строка UUID: так его пишет воркер в candidate_runs.job_id."""
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return None


class LabBase:
    """Лабораторная SQLite только на чтение.

    PeakclipStore здесь не годится: при открытии он накатывает схему, то есть
    пишет в базу воркера, а на месте ненайденного файла молча заводит новый
    пустой — ту самую пустоту, которую выгружать нельзя. connect() тот же по
    форме, поэтому выгрузка лаборатории (export_graded_csv) идёт через него.
    """

    def __init__(self, path):
        self.path = os.path.abspath(path)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(pathlib.Path(self.path).as_uri() + "?mode=ro",
                                     uri=True, timeout=30)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()


class LabIndex:
    """Прогоны сервиса по job_id и кандидаты нужных прогонов."""

    def __init__(self, base):
        self.base = base
        self.by_job = {}
        with base.connect() as db:
            runs = db.execute(
                """SELECT rowid, run_id, job_id, vod_id, started_at, algorithm_version,
                          model, prompt_version, params_json FROM candidate_runs""").fetchall()
            self.roles = {str(row["vod_id"]): row["role"] for row in db.execute(
                "SELECT vod_id, role FROM dataset_vods")}
        for run in runs:
            key = _job_key(run["job_id"])
            if key:
                self.by_job.setdefault(key, []).append(dict(run))
        # Задачу могли перезапустить: свежий прогон — тот, чьи клипы видел человек.
        for found in self.by_job.values():
            found.sort(key=_run_order, reverse=True)
        self.service_runs = sum(len(found) for found in self.by_job.values())
        self._candidates = {}

    def candidate(self, run_id, candidate_id):
        if run_id not in self._candidates:
            with self.base.connect() as db:
                self._candidates[run_id] = {row["candidate_id"]: dict(row) for row in db.execute(
                    """SELECT candidate_id, baseline_rank, rerank_rank, features_json, scores_json
                       FROM candidates WHERE run_id=?""", (run_id,))}
        return self._candidates[run_id].get(candidate_id)

    def find(self, job_key, candidate_id):
        """(прогон, кандидат, None) или (None, None, причина из LOST)."""
        runs = self.by_job.get(job_key)
        if not runs:
            return None, None, "no_run"
        for run in runs:
            found = self.candidate(run["run_id"], candidate_id)
            if found:
                return run, found, None
        return None, None, "no_candidate"


def _run_order(run):
    return run["started_at"] or "", run["rowid"]


def _platform(params, features):
    """Как ml_training._row_platform: из параметров прогона, иначе по признакам."""
    platform = str(params.get("platform") or "").strip().lower()
    if platform in {"twitch", "kick", "youtube"}:
        return platform
    return "youtube" if features.get("replay") else "twitch"


def _seconds(features):
    try:
        return float(features["event_seconds"])
    except (KeyError, TypeError, ValueError):
        return None


def _vote(rating, downloaded, deleted, options):
    """(откуда метка, метка, вес) одного человека или None — голосовать нечем."""
    if rating is not None and options.rating_weight > 0:
        reasons = set(rating["reasons"] or ())
        if (rating["verdict"] != "take" and reasons
                and reasons <= options.production_reasons):
            return "invalid", None, options.rating_weight
        return "rating", options.labels[rating["verdict"]], options.rating_weight
    if downloaded and options.download_weight > 0:
        return "download", options.labels["take"], options.download_weight
    if deleted and options.delete_weight > 0:
        return "delete", options.labels["miss"], options.delete_weight
    return None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def build(ratings, events, lab, options=None, gone=frozenset()):
    """Оценки и сигналы → строки снимка. Возвращает (строки, Report).

    `ratings` и `events` — словари с полями строк clip_ratings и clip_events,
    `gone` — люди, удалившие аккаунт. Без базы: всё нужное приходит сюда.
    """
    options = options or Options()
    report = Report()

    # 1. Человек × клип прогона: что сказал и что делал. Момент берётся из
    # самой строки, а у строки без него — из другой строки того же клипа.
    moment_of = {(item["user_id"], str(item["job_id"]), item["clip_key"]): item["candidate_id"]
                 for item in (*ratings, *events)
                 if item.get("candidate_id") and item.get("clip_key")}
    clips = {}

    def clip(item):
        candidate_id = item.get("candidate_id") or (moment_of.get(
            (item["user_id"], str(item["job_id"]), item["clip_key"]), "")
            if item.get("clip_key") else "")
        key = (item["user_id"], _job_key(item["job_id"]) or str(item["job_id"]), candidate_id)
        return clips.setdefault(key, {"ratings": [], "download": False, "delete": False,
                                      "times": []})

    for rating in ratings:
        report.source["rating"] += 1
        record = clip(rating)
        record["ratings"].append(rating)
        record["times"] += [rating["created_at"], rating["updated_at"]]
    for event in events:
        report.source[event["kind"]] += 1
        record = clip(event)
        record[event["kind"]] = True
        record["times"].append(event["created_at"])

    # 2. Признаки момента: прогон по job_id, кандидат по candidate_id.
    people = {}
    for (user_id, job_key, candidate_id), record in clips.items():
        kind = "rating" if record["ratings"] else "signal"
        reason = None
        if user_id in gone:
            reason = "gone"
        elif not candidate_id:
            reason = "no_moment"
        else:
            run, candidate, reason = lab.find(job_key, candidate_id)
        if reason is None:
            features = json.loads(candidate["features_json"] or "{}")
            platform = _platform(json.loads(run["params_json"] or "{}"), features)
            # Главы и ровная сетка YouTube признаков перемоток не несут —
            # лаборатория такие прогоны в датасет не пускает (training.py).
            if platform == "youtube" and features.get("replay_source") != "heatmap":
                reason = "no_replay"
        if reason:
            report.lost[reason, kind] += 1
            if reason == "no_run" and job_key not in report.lost_jobs:
                report.lost_jobs.append(job_key)
            continue
        report.matched += 1
        record.update(run=run, candidate=candidate, features=features, platform=platform)
        people.setdefault((user_id, run["vod_id"], candidate_id), []).append(record)

    # 3. Голос человека за момент — один, даже если клип был у него в разных прогонах.
    moments = {}
    for (user_id, vod_id, candidate_id), records in people.items():
        rated = [rating for record in records for rating in record["ratings"]]
        rating = max(rated, key=lambda item: item["updated_at"]) if rated else None
        downloaded = any(record["download"] for record in records)
        deleted = any(record["delete"] for record in records)
        if rating is not None and (
                (rating["verdict"] != "take" and downloaded)
                or (rating["verdict"] == "take" and deleted and not downloaded)):
            report.conflicts += 1
        vote = _vote(rating, downloaded, deleted, options)
        if vote is None:
            report.switched_off += 1
            continue
        moments.setdefault((vod_id, candidate_id), []).append({
            "vote": vote, "rating": rating, "downloaded": downloaded, "deleted": deleted,
            "source": max(records, key=lambda record: _run_order(record["run"])),
            "times": [moment for record in records for moment in record["times"]],
        })

    # 4. Голоса людей за момент → одна строка.
    rows = []
    for (vod_id, candidate_id), cast in moments.items():
        source = max((item["source"] for item in cast), key=lambda item: _run_order(item["run"]))
        if source["platform"] == "youtube":
            anchor = _seconds(source["features"])
            kept = [item for item in cast
                    if item["source"]["run"]["run_id"] == source["run"]["run_id"]
                    or (anchor is not None and _seconds(item["source"]["features"]) is not None
                        and abs(_seconds(item["source"]["features"]) - anchor) <= 1.0)]
            report.clashes += len(cast) - len(kept)
            cast = kept
        if len(cast) > 1:
            report.merged += 1
        rows.append(_row(source, cast, options, report, lab))
    rows.sort(key=lambda row: (row["vod_id"], row["run_id"], row["candidate_id"]))
    return rows, report


def _row(source, cast, options, report, lab):
    run, candidate, features = source["run"], source["candidate"], source["features"]
    valid = [item["vote"] for item in cast if item["vote"][0] != "invalid"]
    if valid:
        total = sum(weight for _, _, weight in valid)
        mean = sum(label * weight for _, label, weight in valid) / total
        # Половина — вверх, и без двоичных хвостов: 1.4999999999 — это 1.5.
        relevance = math.floor(round(mean, 9) + 0.5)
        weight = max(weight for _, _, weight in valid)
        status = "graded"
        kinds = {kind for kind, _, _ in valid}
        decided = next(kind for kind in ("rating", "download", "delete") if kind in kinds)
    else:
        relevance, weight, status, decided = None, options.rating_weight, "invalid", "invalid"
    report.rows[decided] += 1
    if status == "graded":
        report.features["chat"] += "rank_percentile" in features
        report.features["media"] += bool(features.get("acoustic"))
        report.features["replay"] += features.get("replay_source") == "heatmap"
    role = lab.roles.get(str(run["vod_id"]))
    if role in PROTECTED_ROLES:
        report.roles[role] += 1

    ratings = [item["rating"] for item in cast if item["rating"] is not None]
    times = sorted(moment for item in cast for moment in item["times"])
    evidence = {
        "people": len(cast),
        "label_from": dict(Counter(item["vote"][0] for item in cast)),
        "verdicts": dict(Counter(rating["verdict"] for rating in ratings)),
        "reasons": dict(Counter(reason for rating in ratings
                                for reason in rating["reasons"] or ())),
        "downloaded": sum(item["downloaded"] for item in cast),
        "deleted": sum(item["deleted"] for item in cast),
    }
    return {
        "run_id": run["run_id"], "vod_id": run["vod_id"],
        "algorithm_version": run["algorithm_version"], "model": run["model"],
        "prompt_version": run["prompt_version"], "run_params_json": run["params_json"],
        "candidate_id": candidate["candidate_id"], "baseline_rank": candidate["baseline_rank"],
        "rerank_rank": candidate["rerank_rank"], "streamer_id": "",
        "label_source": BETA_SOURCE,
        "relevance": "" if relevance is None else relevance,
        "label": "" if relevance is None else relevance,
        "verdict": ("skip" if relevance is None
                    else "approve" if relevance >= 2 else "reject"),
        "review_status": status, "moment_types_json": "[]", "issue_tags_json": "[]",
        "known_viral": 0, "external_url": "", "start_delta": 0.0, "end_delta": 0.0,
        "note": " | ".join(dict.fromkeys(
            rating["note"].strip() for rating in ratings if (rating["note"] or "").strip())),
        "sample_weight": weight, "label_schema_version": LABEL_SCHEMA,
        "created_at": _iso(times[0]) if times else "",
        "updated_at": _iso(times[-1]) if times else "",
        "signal_mode": features.get("signal_mode", ""),
        "transcript_text": features.get("transcript_text", ""),
        "media_status": features.get("media_status", ""),
        "features_json": candidate["features_json"], "scores_json": candidate["scores_json"],
        "job_id": run["job_id"],
        "evidence_json": json.dumps(evidence, ensure_ascii=False, sort_keys=True),
    }


def lab_rows(base):
    """Ручная разметка лаборатории — её собственной выгрузкой, без записи в базу."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "lab.csv")
        # Метод берётся у класса: ему нужен только connect(), а он у LabBase
        # тот же по форме, но на чтение (см. LabBase).
        PeakclipStore.export_graded_csv(base, path)
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))


def write(path, rows):
    """Целиком или никак: недописанный файл не должен выглядеть набором."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def load_beta():
    """Оценки и сигналы из Postgres простыми словарями и кто удалил аккаунт."""
    from sqlalchemy import select

    from db import session_factory
    from models import ClipEvent, ClipRating, User

    with session_factory()() as db:
        gone = set(db.execute(select(User.id).where(User.deleted_at.is_not(None))).scalars())
        ratings = [{"user_id": row.user_id, "job_id": row.job_id, "clip_key": row.clip_key,
                    "candidate_id": row.candidate_id, "verdict": row.verdict,
                    "reasons": list(row.reasons or []), "note": row.note or "",
                    "created_at": row.created_at, "updated_at": row.updated_at}
                   for row in db.execute(select(ClipRating)).scalars()]
        events = [{"user_id": row.user_id, "job_id": row.job_id, "clip_key": row.clip_key,
                   "candidate_id": row.candidate_id, "kind": row.kind,
                   "created_at": row.created_at}
                  for row in db.execute(select(ClipEvent)).scalars()]
    return ratings, events, gone


def _weight(value):
    number = float(value)
    if not 0 <= number <= 1:
        # Как у слабых меток лаборатории (save_weak_labels): бета не тяжелее её оценки.
        raise argparse.ArgumentTypeError("вес — от 0 до 1")
    return number


def _reasons(value):
    reasons = {item.strip() for item in value.split(",") if item.strip()}
    unknown = sorted(reasons - set(REASONS))
    if unknown:
        raise argparse.ArgumentTypeError(
            f"нет таких причин: {', '.join(unknown)}; есть: {', '.join(REASONS)}")
    if "wrong_moment" in reasons:
        raise argparse.ArgumentTypeError("«не тот момент» — как раз про момент")
    return frozenset(reasons)


def parse(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m jobs.beta_export",
        description="Оценки беты из Postgres → строки обучающего набора ранжировщика "
                    "(label_source=beta). Подробности — в docstring jobs/beta_export.py.")
    parser.add_argument("--output", default=os.path.join(CACHE_DIR, "ml", "beta_labels.csv"),
                        help="куда писать CSV (по умолчанию cache/ml/beta_labels.csv)")
    parser.add_argument("--lab-db", default=os.path.join(CACHE_DIR, "peakclip.sqlite3"),
                        help="лабораторная SQLite воркера с прогонами и кандидатами")
    parser.add_argument("--with-lab", action="store_true",
                        help="положить в тот же файл ручную разметку лаборатории")
    for verdict, word in zip(VERDICTS, ("беру", "так себе", "мимо"), strict=True):
        parser.add_argument(f"--{verdict}", type=int, choices=range(4),
                            default=DEFAULT_LABELS[verdict],
                            help=f"метка 0–3 за «{word}» (по умолчанию "
                                 f"{DEFAULT_LABELS[verdict]})")
    defaults = Options()
    for name, what in (("rating", "строки по оценке"), ("download", "«скачал» без оценки"),
                       ("delete", "«удалил» без оценки и скачивания")):
        default = getattr(defaults, f"{name}_weight")
        parser.add_argument(f"--{name}-weight", type=_weight, default=default,
                            help=f"вес: {what}, 0–1, 0 — не учитывать (по умолчанию {default})")
    parser.add_argument("--production-reasons", type=_reasons,
                        default=",".join(sorted(PRODUCTION_REASONS)),
                        help="причины про изготовление клипа, а не про момент; "
                             "пустая строка — верить каждому слову")
    args = parser.parse_args(argv)
    options = Options(labels={verdict: getattr(args, verdict) for verdict in VERDICTS},
                      rating_weight=args.rating_weight,
                      download_weight=args.download_weight,
                      delete_weight=args.delete_weight,
                      production_reasons=args.production_reasons)
    return args, options


def _lost_lines(report):
    for reason, title in LOST.items():
        ratings, signals = report.lost[reason, "rating"], report.lost[reason, "signal"]
        if not (ratings or signals):
            continue
        parts = ([f"оценок {ratings}"] if ratings else []) + (
            [f"сигналов без оценки {signals}"] if signals else [])
        line = f"  {title}: {', '.join(parts)}"
        if reason == "no_run":
            shown = report.lost_jobs[:5]
            line += f" (прогоны: {', '.join(shown)}{', …' if len(report.lost_jobs) > 5 else ''})"
        yield line


def print_report(report, rows, lab_path, lab, lab_count=None, overlap=0):
    lost = sum(report.lost.values())
    print(f"Лабораторная база: {lab_path} (прогонов сервиса: {lab.service_runs})")
    print(f"Бета в Postgres: оценок {report.source['rating']}, "
          f"скачиваний {report.source['download']}, удалений {report.source['delete']}")
    print(f"Голосов «человек × клип»: {report.matched + lost} — легли на признаки "
          f"{report.matched}, не выгружены {lost}" + (":" if lost else ""))
    for line in _lost_lines(report):
        print(line)
    graded = len(rows) - report.rows["invalid"]
    vods = len({row["vod_id"] for row in rows})
    print(f"Строк: {len(rows)} на {vods} записях — по оценке {report.rows['rating']}, "
          f"по скачиванию {report.rows['download']}, по удалению {report.rows['delete']}, "
          f"invalid {report.rows['invalid']} (оценка не про момент)")
    notes = []
    if report.conflicts:
        notes.append(f"слово расходится с действием: {report.conflicts}")
    if report.merged:
        notes.append(f"моментов с голосами нескольких людей: {report.merged}")
    if report.clashes:
        notes.append(f"YouTube, тот же номер — другой момент, не слито: {report.clashes}")
    if report.switched_off:
        notes.append(f"голосов без метки (вес 0): {report.switched_off}")
    if notes:
        print("  " + "; ".join(notes))
    print(f"Признаки у {graded} строк с меткой: чат {report.features['chat']}, "
          f"звук и речь {report.features['media']}, перемотки {report.features['replay']}")
    if report.roles:
        print("На записях с ролью в лаборатории (обучение отрежет их само): " + ", ".join(
            f"{role} {count}" for role, count in sorted(report.roles.items())))
    if lab_count is not None:
        print(f"Ручная разметка лаборатории — строк: {lab_count}; моментов и там, и в бете: "
              f"{overlap} — загрузчик возьмёт лабораторную")


def main(argv=None):
    args, options = parse(argv)
    if not settings.database_url:
        print("Не задан PEAKCLIP_DATABASE_URL — оценок беты в этой установке нет")
        return 1
    if not os.path.isfile(args.lab_db):
        print(f"Лабораторной базы нет: {args.lab_db}. Признаки моментов пишет воркер в свой "
              "cache — запустите команду в контейнере приложения или укажите --lab-db. "
              "Файл не писался.")
        return 1
    base = LabBase(args.lab_db)
    try:
        lab = LabIndex(base)
    except sqlite3.Error as exc:
        print(f"{args.lab_db} не открылась как лабораторная база ({exc}). Файл не писался.")
        return 1
    if not lab.service_runs:
        print(f"В {args.lab_db} нет ни одного прогона сервиса — это не база воркера, и "
              "оценкам не на что лечь. На хосте по умолчанию берётся phase0/cache; база "
              "воркера — app/cache/peakclip.sqlite3 (в контейнере /app/cache). "
              "Файл не писался.")
        return 1

    ratings, events, gone = load_beta()
    if not ratings and not events:
        print("Оценок и сигналов беты пока нет — выгружать нечего, файл не писался")
        return 0
    rows, report = build(ratings, events, lab, options, gone)
    if not rows:
        print_report(report, rows, args.lab_db, lab)
        print("Ни одна оценка не легла на признаки — файл не писался")
        return 1

    manual, overlap = None, 0
    if args.with_lab:
        manual = lab_rows(base)
        known = {(row["vod_id"], row["candidate_id"]) for row in manual}
        overlap = sum((row["vod_id"], row["candidate_id"]) in known for row in rows)
    write(args.output, (manual or []) + rows)
    print_report(report, rows, args.lab_db, lab, None if manual is None else len(manual),
                 overlap)
    print(f"Записано: {args.output} — label_source={BETA_SOURCE}; загрузчик обучения берёт "
          "этот источник только с include_weak=True")
    return 0


if __name__ == "__main__":
    sys.exit(main())
