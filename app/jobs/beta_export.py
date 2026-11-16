"""Оценки закрытой беты → обучающий набор ранжировщика моментов.

Бета пишет в Postgres, что человек сказал о клипе — оценку 0–3 с причинами
(clip_ratings), — и что он с ним сделал: скачал, удалил
(clip_events). К каждой строке приложен снимок момента на ту минуту
(jobs/clip_feedback.snapshot): признаки кандидата, параметры прогона, версия
клипа и место в выдаче. Эта команда перекладывает их в строки снимка обучения —
формат storage.export_graded_csv, который читает ml_training.load_labeled_rows.
Переобучения и замены модели здесь нет: только файл, а учить ли на нём, решает
тот, кто запускает train_ranker.

    docker compose exec peakclip python -m jobs.beta_export                    # дев-стек
    docker compose -f docker-compose.prod.yml exec api python -m jobs.beta_export
    ... --output cache/ml/beta.csv --download-weight 0 --delete-label 1
    ... --with-lab --lab-db cache/peakclip.sqlite3    # осознанно смешать с лабораторией
    ... --per-vote                                    # голоса по моделям, не для обучения

Нужен только Postgres: признаки лежат в снимках, база воркера выгрузке не
нужна. Снимок бывает без признаков — когда их не нашлось в минуту оценки ни в
пуле результата, ни в базе воркера; строки, записанные до снимков (миграция
b7e2c4f19a85), снимка не имеют вовсе. И те и другие считаются и печатаются, а
не теряются молча.

Отдельный источник. У строк беты label_source=beta. Загрузчик обучения
считает ручной правдой только training, validation, test и comparison;
остальное для него — слабая разметка: берётся лишь с include_weak=True, в
проверку на отложенной записи не идёт и уступает момент, у которого есть
лабораторная оценка. По умолчанию в файле только бета. --with-lab кладёт рядом
ручную разметку лаборатории (её собственной выгрузкой, из базы --lab-db) —
смешивание решается флагом, а не умолчанием, и бета в общем файле остаётся
beta. Лабораторная разметка живёт там, где её ставили: на хосте config по
умолчанию берёт phase0/cache, в контейнере — /app/cache.

Оценка → метка (шкала лаборатории 0–3, docs/ACTIVE_TRAINING.md). Цифры у
беты те же, кроме нуля (решение 2026-10-18):

    0 · сломан         → invalid  нет звука, плохая картинка — о моменте ничего
    1 · слабый         → 1        «Слабый: интересное есть, клип слабый»
    2 · хороший        → 2        «Хороший: оставил бы для публикации»
    3 · очень сильный  → 3        «Один из лучших»

Лабораторного «0 · мимо» оценка беты не даёт: пустой момент там тоже 1.
Сломанный клип пишется review_status=invalid, как «Invalid» лаборатории, —
остаётся для разбора, а загрузчик его пропускает.

Причины. Ранжировщик выбирает МОМЕНТ, а обрезанные начало и конец, кадр 9:16,
субтитры и название — про изготовление клипа (--production-reasons).
«Слабый», у которого все причины такие, о моменте ничего не говорит: его
обидел монтаж, а не момент, и строка тоже пишется invalid. Есть «не тот
момент» или причин нет вовсе — цифра берётся как есть; у 2 и 3 причин нет.

Веса (sample_weight; у лаборатории 1.0 — оценка 0–3, 0.5 — старая бинарная,
0.2 — автоматическая по Twitch Clips) и метки сигналов:

    оценка   --rating-weight 1.0     цифра весит как оценка лаборатории
    скачал   --download-weight 0.5   метка 2 (--download-label): скачал — значит взял
    удалил   --delete-weight 0.2     метка 0 (--delete-label): удаляют и для уборки

Оценка сильнее действий: при ней сигналы метку не меняют, а расхождения
(0 или 1, но скачал; 2 или 3, но удалил, не скачав) считаются и печатаются. Без
оценки решает скачивание и только без него — удаление: скачал и удалил — это
уборка после того, как взял. Вес 0 выключает свой вид, и решает следующий.

Один момент — одна строка. Загрузчик всё равно оставит на пару «запись +
момент» одну строку, а от остальных — только счётчик в аудите, поэтому
мнения сводятся здесь. От человека — один голос: его последняя оценка, иначе
сигнал. Голоса нескольких людей — средняя метка с их весами, округлённая к
ближайшей (половина — вверх); вес строки — самый сильный голос. Признаки — из
снимка самого свежего прогона с этим моментом. Номер момента у YouTube
позиционный ({vod}-youtube-{i}), и в другом прогоне той же записи под ним
бывает другой момент: такие голоса не сливаются, а считаются.

Чей голос. Метка строки — про момент, и голоса из прогонов разных моделей
в ней общие; параметры строки — самого свежего прогона. Поэтому у каждого
голоса до объединения сохраняется своё происхождение (evidence_json → votes):
модель прогона (model_track: active или staged_v3, и эксперимент) и кто
поставил момент в набор (picked_by: model, chat, chat+model, user — выбрал
человек, extension — дорезка из пула). Сравнивать модели — режимом
--per-vote: строка на человека × клип прогона, без объединения, и сводка
средней метки по модели; честное сравнение — по picked_by=model.

Что не легло в набор, считается по причинам: аккаунт удалён (такие не
выгружаются), у клипа нет момента, нет снимка, в снимке нет признаков, YouTube
без карты перемоток (главы и ровная сетка — признаков у них нет, лаборатория
их тоже не берёт).

Готовые клипы Twitch (режим «Готовый клип», 2026-11-07). Их момент выбрал
человек, а в снимке у него только время и название: признаков чата и звука
нет, а метки почти все 2–3 — модель выучила бы «нет признаков — хорошо».
Такие голоса в набор не идут и не теряются: они пишутся своим списком
(--ready-output) с записью стрима — номер, подсказка Twitch и окно, где клип
нашёлся в записи (twitch_clip.twitch_stream; у прежних снимков — из кэша
метаданных клипа). Признаки им соберут по записи стрима тем же кодом, что у
обычной нарезки, привязав клип к кандидату с тем же окном; признаки
Twitch-клипов (twitch_*) для них — утечка: клип существует по определению.

Кто поставил момент у оценки, снятой, пока «два способа» ещё резали, —
по группам выдачи закончившегося прогона (load_beta, _provenance): в снимке
их нет, runner пишет их в конце.
"""
import argparse
import csv
import hashlib
import json
import math
import os
import pathlib
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import twitch_clip  # noqa: E402
from config import CACHE_DIR  # noqa: E402
from jobs import clip_feedback  # noqa: E402
from ml_features import CHAT_FEATURES  # noqa: E402
from models.clip_feedback import REASONS  # noqa: E402
from settings import settings  # noqa: E402
from storage import PeakclipStore  # noqa: E402

BETA_SOURCE = "beta"
# Схема меток сменилась вместе со шкалой (2026-10-18): строки прежней
# выгрузки — beta-verdict-v1, где «беру» было 2, а тройки не было вовсе.
LABEL_SCHEMA = "beta-grade-v1"
# Цифра оценки → метка обучения; 0 (сломан) метки не получает — invalid.
DEFAULT_LABELS = {1: 1, 2: 2, 3: 3}
DOWNLOAD_LABEL = 2
DELETE_LABEL = 0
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
# Голоса до объединения (--per-vote) — не снимок обучения, а таблица для
# сравнения моделей: строка на человека × клип прогона. person — не id, а
# обезличенный ключ: видно, что голоса одного человека, но не чьи.
VOTE_FIELDS = [
    "person", "job_id", "vod_id", "candidate_id", "platform", "reranker", "model_track",
    "model_experiment_id", "picked_by", "ml_rank", "chat_rank", "shown_clip", "shown_of",
    "model_seen_vod", "label_from", "grade", "label", "review_status", "sample_weight",
    "reasons", "downloaded", "deleted", "has_features", "created_at", "updated_at",
]

# Почему голос не лёг в набор — в порядке печати.
LOST = {
    "gone": "аккаунт удалён",
    "no_moment": "у клипа нет момента",
    "no_snapshot": "нет снимка момента (записано до снимков)",
    "no_features": "в снимке нет признаков момента",
    "no_replay": "YouTube без карты перемоток",
}
PROTECTED_ROLES = ("validation", "evaluation", "test", "excluded")

# Готовые клипы Twitch без признаков момента — не в обучающий набор, а в свой
# список (--ready-output): по записи стрима признаки соберут потом. Строка —
# голос человека × клип прогона, как у --per-vote.
READY_FIELDS = [
    "person", "job_id", "slug", "candidate_id", "channel", "clip_created_at",
    "stream_vod_id", "vod_offset", "window_start", "window_end", "link_from",
    "label_from", "grade", "label", "review_status", "sample_weight", "reasons",
    "downloaded", "deleted", "created_at", "updated_at",
]
# Чатовые признаки момента — без длины: длина есть и у готового клипа.
MOMENT_CHAT = tuple(name for name in CHAT_FEATURES if name != "duration")


@dataclass(frozen=True)
class Options:
    """Как оценки и действия становятся метками — см. docstring модуля."""
    labels: dict = field(default_factory=lambda: dict(DEFAULT_LABELS))
    rating_weight: float = 1.0
    download_weight: float = 0.5
    delete_weight: float = 0.2
    download_label: int = DOWNLOAD_LABEL
    delete_label: int = DELETE_LABEL
    production_reasons: frozenset = PRODUCTION_REASONS


@dataclass
class Report:
    """Что было в Postgres, что легло в набор, а что и почему — нет."""
    source: Counter = field(default_factory=Counter)  # оценки, скачивания, удаления
    lost: Counter = field(default_factory=Counter)  # (причина, оценка|сигнал) → голосов
    lost_jobs: list = field(default_factory=list)  # прогоны со снимками без признаков
    matched: int = 0
    conflicts: int = 0
    switched_off: int = 0
    merged: int = 0
    clashes: int = 0
    rows: Counter = field(default_factory=Counter)  # по чему строка получила метку
    features: Counter = field(default_factory=Counter)
    roles: Counter = field(default_factory=Counter)
    ready: Counter = field(default_factory=Counter)  # оценка|сигнал → готовых клипов
    ready_rows: list = field(default_factory=list)  # их список (READY_FIELDS)


def _job_key(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        return str(value)


class LabBase:
    """Лабораторная SQLite только на чтение — для --with-lab.

    PeakclipStore здесь не годится: при открытии он накатывает схему, то есть
    пишет в чужую базу, а на месте ненайденного файла молча заводит новый
    пустой. connect() тот же по форме, поэтому выгрузка лаборатории
    (export_graded_csv) идёт через него.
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


def lab_rows(base):
    """Ручная разметка лаборатории — её собственной выгрузкой, без записи в базу."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "lab.csv")
        # Метод берётся у класса: ему нужен только connect(), а он у LabBase
        # тот же по форме, но на чтение (см. LabBase).
        PeakclipStore.export_graded_csv(base, path)
        with open(path, encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))


def lab_roles(base):
    """Роли записей в лаборатории: validation и test обучение отрезает само."""
    with base.connect() as db:
        return {str(row["vod_id"]): row["role"]
                for row in db.execute("SELECT vod_id, role FROM dataset_vods")}


def _platform(run):
    """Как ml_training._row_platform: из параметров прогона, иначе по признакам."""
    for value in (run.get("platform"), (run.get("params") or {}).get("platform")):
        platform = str(value or "").strip().lower()
        if platform in {"twitch", "kick", "youtube"}:
            return platform
    return "twitch"


def _seconds(candidate):
    try:
        return float(candidate["event_seconds"])
    except (KeyError, TypeError, ValueError):
        return None


def _vote(rating, downloaded, deleted, options):
    """(откуда метка, метка, вес) одного человека или None — голосовать нечем."""
    if rating is not None and options.rating_weight > 0:
        grade = rating["grade"]
        reasons = set(rating["reasons"] or ())
        # 0 — клип сломан; «слабый» только из-за монтажа — момент не судили.
        if grade not in options.labels or (
                grade < 2 and reasons and reasons <= options.production_reasons):
            return "invalid", None, options.rating_weight
        return "rating", options.labels[grade], options.rating_weight
    if downloaded and options.download_weight > 0:
        return "download", options.download_label, options.download_weight
    if deleted and options.delete_weight > 0:
        return "delete", options.delete_label, options.delete_weight
    return None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _order(source):
    """Свежесть снимка: сначала прогон, потом минута действия."""
    return str(source["moment"]["run"].get("started_at") or ""), source["time"]


def _provenance(moment, candidate_id, final_groups=None):
    """Чей это голос по выбору: модель прогона и кто поставил момент в набор.

    Снимки v2 несут это в месте выдачи (clip_feedback.pick_source, model_of);
    у v1 выводится тем же правилом из записи клипа, групп выдачи и параметров
    прогона, лежащих в снимке.

    Оценка у идущей «двумя способами» нарезки снята без групп выдачи: их
    runner пишет в конце. Тогда кто поставил момент, решают группы
    закончившегося прогона (`final_groups`, load_beta), а без них — unknown.
    До 2026-11-07 такой голос записывался как picked_by=local_ml.
    """
    run = moment.get("run") or {}
    position = moment.get("position") or {}
    clip = moment.get("clip") or {}
    groups, params = run.get("ranking_groups"), run.get("params") or {}
    late = (not groups and params.get("reranker") == "local_ml")
    if late and final_groups:
        groups = final_groups
    picked = position.get("picked_by")
    if not picked or (late and picked in ("local_ml", "unknown")):
        picked = clip_feedback.pick_source(candidate_id, clip, groups, params)
    if "model_track" in position:
        track, experiment = position.get("model_track"), position.get("model_experiment_id")
        if late and not experiment:
            experiment = (groups or {}).get("model_experiment_id")
    else:
        track, experiment = clip_feedback.model_of(clip, groups, params)
    seen = clip.get("model_seen_vod")
    if seen is None:
        seen = (groups or {}).get("model_seen_vod")
    return {"job_id": run.get("job_id") or "", "reranker": params.get("reranker") or "off",
            "model_track": track or "", "model_experiment_id": experiment or "",
            "picked_by": picked, "ml_rank": position.get("ml_rank"),
            "chat_rank": position.get("chat_rank"), "shown_clip": position.get("clip"),
            "shown_of": position.get("clips"), "model_seen_vod": seen}


def _ready(candidate):
    """Момент — готовый клип Twitch (twitch_clip.moment), а не всплеск записи."""
    candidate = candidate or {}
    return candidate.get("mode") == "clip" or "clip_source" in candidate


def _signals(candidate):
    """Есть ли у момента признаки, на которых учится модель: чат, звук, перемотки."""
    candidate = candidate or {}
    return bool(any(name in candidate for name in MOMENT_CHAT) or candidate.get("acoustic")
                or candidate.get("replay_source") == "heatmap")


def _person(user_id):
    return hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:8]


def stream_link(moment):
    """(запись стрима готового клипа, откуда она известна): snapshot | cache | none.

    С 2026-11-07 запись лежит в моменте (clip_source.stream). У прежних
    снимков — из кэша метаданных клипа (twitch_clip.cached_stream), а окно в
    записи — по границам кандидата: у клипа, найденного в записи, это её
    секунды (twitch_clip.moment).
    """
    candidate = moment.get("candidate") or {}
    source = candidate.get("clip_source") or {}
    slug = str(candidate.get("candidate_id") or "").removesuffix("-clip")
    if source.get("stream"):
        return dict(source["stream"]), "snapshot"
    stream = twitch_clip.cached_stream(slug)
    if stream is None:
        return {"slug": slug, "vod_id": None, "vod_offset": None, "window": None}, "none"
    if source.get("from_vod") and stream.get("vod_id"):
        try:
            stream["window"] = {"start": float(candidate["clip_start"]),
                                "end": float(candidate["clip_end"])}
        except (KeyError, TypeError, ValueError):
            pass
    return stream, "cache"


def _ready_row(user_id, job_key, candidate_id, record, featured, options):
    """Строка списка готовых клипов (READY_FIELDS) или None — голос выключен."""
    rating = (max(record["ratings"], key=lambda item: item["updated_at"])
              if record["ratings"] else None)
    vote = _vote(rating, record["download"], record["delete"], options)
    if vote is None:
        return None
    decided, label, weight = vote
    moment = max(featured, key=lambda item: item["time"])["moment"]
    stream, link_from = stream_link(moment)
    window = stream.get("window") or {}
    times = sorted(record["times"])
    return {
        "person": _person(user_id), "job_id": job_key, "slug": stream.get("slug") or "",
        "candidate_id": candidate_id, "channel": stream.get("channel") or "",
        "clip_created_at": stream.get("created_at") or "",
        "stream_vod_id": stream.get("vod_id") or "",
        "vod_offset": "" if stream.get("vod_offset") is None else stream["vod_offset"],
        "window_start": window.get("start", ""), "window_end": window.get("end", ""),
        "link_from": link_from, "label_from": decided,
        "grade": "" if rating is None else rating["grade"],
        "label": "" if label is None else label,
        "review_status": "invalid" if decided == "invalid" else "graded",
        "sample_weight": weight,
        "reasons": json.dumps(list((rating or {}).get("reasons") or []), ensure_ascii=False),
        "downloaded": int(record["download"]), "deleted": int(record["delete"]),
        "created_at": _iso(times[0]) if times else "",
        "updated_at": _iso(times[-1]) if times else "",
    }


def _signal_record(records, kind):
    """Запись, где был сигнал этого вида, — самая свежая."""
    return max((record for record in records if record[kind]),
               key=lambda record: max(record["times"]))


def _collect(ratings, events, report):
    """Человек × клип прогона: что сказал, что делал и какие снимки сняты.

    Момент берётся из самой строки, а у строки без него — из другой строки
    того же клипа. Общий первый шаг и обучающей строки (build), и голосов
    до объединения (build_votes).
    """
    moment_of = {(item["user_id"], str(item["job_id"]), item["clip_key"]): item["candidate_id"]
                 for item in (*ratings, *events)
                 if item.get("candidate_id") and item.get("clip_key")}
    clips = {}

    def clip(item, when):
        candidate_id = item.get("candidate_id") or (moment_of.get(
            (item["user_id"], str(item["job_id"]), item["clip_key"]), "")
            if item.get("clip_key") else "")
        key = (item["user_id"], _job_key(item["job_id"]), candidate_id)
        record = clips.setdefault(key, {"ratings": [], "download": False, "delete": False,
                                        "times": [], "moments": []})
        if item.get("moment"):
            record["moments"].append({"moment": item["moment"], "time": when,
                                      "final_groups": item.get("final_groups")})
        return record

    for rating in ratings:
        report.source["rating"] += 1
        record = clip(rating, rating["updated_at"])
        record["ratings"].append(rating)
        record["times"] += [rating["created_at"], rating["updated_at"]]
    for event in events:
        report.source[event["kind"]] += 1
        record = clip(event, event["created_at"])
        record[event["kind"]] = True
        record["times"].append(event["created_at"])
    return clips


def build(ratings, events, options=None, gone=frozenset(), roles=None):
    """Оценки и сигналы со снимками → строки снимка обучения: (строки, Report).

    `ratings` и `events` — словари с полями строк clip_ratings и clip_events,
    включая `moment`; `gone` — люди, удалившие аккаунт; `roles` — роли
    записей в лаборатории, если она под рукой. Без базы: всё приходит сюда.

    Голоса за момент сводятся в одну строку — метка про момент, а не про
    модель. Чей был каждый голос (модель прогона, кто поставил момент),
    остаётся в evidence_json → votes; сравнивать модели — по build_votes.
    """
    options = options or Options()
    report = Report()

    # 1. Человек × клип прогона.
    clips = _collect(ratings, events, report)

    # 2. Снимок момента: самый свежий из тех, где признаки нашлись.
    people = {}
    for (user_id, job_key, candidate_id), record in clips.items():
        kind = "rating" if record["ratings"] else "signal"
        featured = [item for item in record["moments"] if item["moment"].get("candidate")]
        reason = None
        if user_id in gone:
            reason = "gone"
        elif not candidate_id:
            reason = "no_moment"
        elif not record["moments"]:
            reason = "no_snapshot"
        elif not featured:
            reason = "no_features"
            if job_key not in report.lost_jobs:
                report.lost_jobs.append(job_key)
        elif all(_ready(item["moment"]["candidate"])
                 and not _signals(item["moment"]["candidate"]) for item in featured):
            # Готовый клип: в снимке время и название, а признаков момента
            # нет — их считают по записи стрима, отдельно. Не потеря, а очередь.
            report.ready[kind] += 1
            row = _ready_row(user_id, job_key, candidate_id, record, featured, options)
            if row is None:
                report.switched_off += 1
            else:
                report.ready_rows.append(row)
            continue
        if reason is None:
            source = max(featured, key=lambda item: item["time"])
            run, candidate = source["moment"]["run"], source["moment"]["candidate"]
            source["platform"] = _platform(run)
            # Главы и ровная сетка YouTube признаков перемоток не несут —
            # лаборатория такие прогоны в датасет не пускает (training.py).
            if (source["platform"] == "youtube"
                    and candidate.get("replay_source") != "heatmap"):
                reason = "no_replay"
        if reason:
            report.lost[reason, kind] += 1
            continue
        report.matched += 1
        record["source"] = source
        vod_id = str(run.get("vod_id") or "")
        people.setdefault((user_id, vod_id, candidate_id), []).append(record)

    # 3. Голос человека за момент — один, даже если клип был у него в разных прогонах.
    moments = {}
    for (user_id, vod_id, candidate_id), records in people.items():
        rated = [(rating, record) for record in records for rating in record["ratings"]]
        rating, decider = (max(rated, key=lambda pair: pair[0]["updated_at"])
                           if rated else (None, None))
        downloaded = any(record["download"] for record in records)
        deleted = any(record["delete"] for record in records)
        if rating is not None and (
                (rating["grade"] < 2 and downloaded)
                or (rating["grade"] >= 2 and deleted and not downloaded)):
            report.conflicts += 1
        vote = _vote(rating, downloaded, deleted, options)
        if vote is None:
            report.switched_off += 1
            continue
        # Чей голос — по записи, где решилось: оценка, а без неё — сигнал.
        decider = decider or _signal_record(records, vote[0])
        moments.setdefault((vod_id, candidate_id), []).append({
            "vote": vote, "rating": rating, "downloaded": downloaded, "deleted": deleted,
            "source": max((record["source"] for record in records), key=_order),
            "times": [moment for record in records for moment in record["times"]],
            "provenance": _provenance(decider["source"]["moment"], candidate_id,
                                      decider["source"].get("final_groups")),
        })

    # 4. Голоса людей за момент → одна строка.
    rows = []
    for (vod_id, candidate_id), cast in moments.items():
        source = max((item["source"] for item in cast), key=_order)
        if source["platform"] == "youtube":
            anchor = _seconds(source["moment"]["candidate"])
            kept = []
            for item in cast:
                seconds = _seconds(item["source"]["moment"]["candidate"])
                same_run = (item["source"]["moment"]["run"].get("job_id")
                            == source["moment"]["run"].get("job_id"))
                if same_run or (anchor is not None and seconds is not None
                                and abs(seconds - anchor) <= 1.0):
                    kept.append(item)
            report.clashes += len(cast) - len(kept)
            cast = kept
        if len(cast) > 1:
            report.merged += 1
        rows.append(_row(vod_id, candidate_id, source, cast, options, report, roles or {}))
    rows.sort(key=lambda row: (row["vod_id"], row["run_id"], row["candidate_id"]))
    report.ready_rows.sort(key=lambda row: (row["slug"], row["job_id"], row["person"]))
    return rows, report


def _row(vod_id, candidate_id, source, cast, options, report, roles):
    moment = source["moment"]
    run, candidate = moment["run"], moment["candidate"]
    position = moment.get("position") or {}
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
        report.features["chat"] += "rank_percentile" in candidate
        report.features["media"] += bool(candidate.get("acoustic"))
        report.features["replay"] += candidate.get("replay_source") == "heatmap"
        report.features["lab"] += moment.get("features_from") == "lab"
    if roles.get(vod_id) in PROTECTED_ROLES:
        report.roles[roles[vod_id]] += 1

    # Параметры прогона — как у лаборатории: загрузчик берёт из них площадку.
    params = dict(run.get("params") or {})
    params["platform"] = source["platform"]
    ratings = [item["rating"] for item in cast if item["rating"] is not None]
    times = sorted(moment for item in cast for moment in item["times"])
    evidence = {
        "people": len(cast),
        "label_from": dict(Counter(item["vote"][0] for item in cast)),
        "grades": dict(Counter(str(rating["grade"]) for rating in ratings)),
        "reasons": dict(Counter(reason for rating in ratings
                                for reason in rating["reasons"] or ())),
        "downloaded": sum(item["downloaded"] for item in cast),
        "deleted": sum(item["deleted"] for item in cast),
        "features_from": moment.get("features_from"),
        "shown": {"clip": position.get("clip"), "of": position.get("clips")},
        "version_id": ((moment.get("clip") or {}).get("clip_version") or {}).get("version_id"),
        # Голоса до объединения: метка строки — общая, а модель и выбор у
        # каждого свои (прогон в параметрах строки — только самый свежий).
        "votes": sorted(({**item["provenance"], "label_from": item["vote"][0],
                          "label": item["vote"][1]} for item in cast),
                        key=lambda vote: (vote["job_id"], vote["label_from"])),
    }
    return {
        # Прогон лаборатории, если он известен, — тот же, что у её строк.
        "run_id": run.get("lab_run_id") or run.get("job_id") or "", "vod_id": vod_id,
        "algorithm_version": "", "model": "", "prompt_version": "",
        "run_params_json": json.dumps(params, ensure_ascii=False),
        "candidate_id": candidate_id,
        # Место в выдаче: по чату (у Twitch и Kick пул идёт по чату) и у модели.
        "baseline_rank": position.get("chat_rank") or position.get("pool"),
        "rerank_rank": position.get("ml_rank"),
        "streamer_id": "",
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
        "signal_mode": candidate.get("signal_mode", ""),
        "transcript_text": candidate.get("transcript_text", ""),
        "media_status": candidate.get("media_status", ""),
        "features_json": json.dumps(candidate, ensure_ascii=False),
        "scores_json": json.dumps(candidate.get("rerank") or {}, ensure_ascii=False),
        "job_id": run.get("job_id") or "",
        "evidence_json": json.dumps(evidence, ensure_ascii=False, sort_keys=True),
    }


def build_votes(ratings, events, options=None, gone=frozenset()):
    """Голоса до объединения — строка на человека × клип прогона: (строки, Report).

    Для сравнения моделей, а не для обучения: у каждого голоса — модель
    прогона, где он отдан, и кто поставил момент в набор (_provenance). Один
    момент в прогонах двух моделей — две строки, каждая со своей моделью.
    Признаки здесь не нужны, нужен снимок: без него неизвестен прогон.
    """
    options = options or Options()
    report = Report()
    rows = []
    for (user_id, _job, candidate_id), record in _collect(ratings, events, report).items():
        kind = "rating" if record["ratings"] else "signal"
        reason = ("gone" if user_id in gone else "no_moment" if not candidate_id
                  else "no_snapshot" if not record["moments"] else None)
        if reason:
            report.lost[reason, kind] += 1
            continue
        rating = (max(record["ratings"], key=lambda item: item["updated_at"])
                  if record["ratings"] else None)
        vote = _vote(rating, record["download"], record["delete"], options)
        if vote is None:
            report.switched_off += 1
            continue
        report.matched += 1
        decided, label, weight = vote
        report.rows[decided] += 1
        latest = max(record["moments"], key=lambda item: item["time"])
        moment = latest["moment"]
        run = moment.get("run") or {}
        times = sorted(record["times"])
        candidate = moment.get("candidate")
        rows.append({
            **_provenance(moment, candidate_id, latest.get("final_groups")),
            "person": _person(user_id),
            "vod_id": str(run.get("vod_id") or ""), "candidate_id": candidate_id,
            "platform": _platform(run), "label_from": decided,
            "grade": "" if rating is None else rating["grade"],
            "label": "" if label is None else label,
            "review_status": "invalid" if decided == "invalid" else "graded",
            "sample_weight": weight,
            "reasons": json.dumps(list((rating or {}).get("reasons") or []), ensure_ascii=False),
            "downloaded": int(record["download"]), "deleted": int(record["delete"]),
            # У готового клипа без сигналов в снимке есть время и название,
            # но признаков момента нет.
            "has_features": int(bool(candidate) and (not _ready(candidate)
                                                     or _signals(candidate))),
            "created_at": _iso(times[0]) if times else "",
            "updated_at": _iso(times[-1]) if times else "",
        })
    rows.sort(key=lambda row: (row["vod_id"], row["job_id"], row["candidate_id"], row["person"]))
    return rows, report


def write(path, rows, fields=None):
    """Целиком или никак: недописанный файл не должен выглядеть набором."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = f"{path}.{uuid.uuid4().hex}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields or FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


def load_beta():
    """Оценки и сигналы со снимками из Postgres и кто удалил аккаунт."""
    from sqlalchemy import or_, select
    from sqlalchemy.orm import undefer

    from db import session_factory
    from models import ClipEvent, ClipRating, Job, User

    with session_factory()() as db:
        gone = set(db.execute(select(User.id).where(User.deleted_at.is_not(None))).scalars())
        # A failed run can have ratings from its partial phase, but those
        # clips are not training data. Keep orphan labels from deleted
        # successful runs: feedback intentionally outlives their Job rows.
        ratings = [{"user_id": row.user_id, "job_id": row.job_id, "clip_key": row.clip_key,
                    "candidate_id": row.candidate_id, "grade": row.grade,
                    "reasons": list(row.reasons or []), "note": row.note or "",
                    "moment": row.moment,
                    "created_at": row.created_at, "updated_at": row.updated_at}
                   for row in db.execute(select(ClipRating).outerjoin(Job, Job.id == ClipRating.job_id)
                                         .where(or_(Job.id.is_(None), Job.status != "error"))
                                         .options(undefer(ClipRating.moment))).scalars()]
        events = [{"user_id": row.user_id, "job_id": row.job_id, "clip_key": row.clip_key,
                   "candidate_id": row.candidate_id, "kind": row.kind,
                   "moment": row.moment, "created_at": row.created_at}
                  for row in db.execute(select(ClipEvent).outerjoin(Job, Job.id == ClipEvent.job_id)
                                        .where(or_(Job.id.is_(None), Job.status != "error"))
                                        .options(undefer(ClipEvent.moment))).scalars()]
        # Снимки у идущей «двумя способами» нарезки — без групп выдачи; кто
        # поставил момент, скажут группы закончившегося прогона (_provenance).
        waiting = {item["job_id"] for item in (*ratings, *events) if _awaits_groups(item)}
        final = {}
        if waiting:
            for job_id, result in db.execute(select(Job.id, Job.result).where(
                    Job.id.in_(waiting))):
                groups = (result or {}).get("ranking_groups")
                if groups:
                    final[job_id] = groups
        for item in (*ratings, *events):
            item["final_groups"] = final.get(item["job_id"])
    return ratings, events, gone


def _awaits_groups(item):
    run = (item.get("moment") or {}).get("run") or {}
    return (not run.get("ranking_groups")
            and (run.get("params") or {}).get("reranker") == "local_ml")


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
        description="Оценки беты со снимками моментов из Postgres → строки обучающего "
                    "набора ранжировщика (label_source=beta). Подробности — в docstring "
                    "jobs/beta_export.py.")
    parser.add_argument("--output", default=None,
                        help="куда писать CSV (по умолчанию cache/ml/beta_labels.csv, "
                             "с --per-vote — cache/ml/beta_votes.csv)")
    parser.add_argument("--per-vote", action="store_true",
                        help="голоса до объединения, строка на человека × клип прогона, "
                             "с моделью прогона и тем, кто поставил момент: для сравнения "
                             "моделей, а не для обучения")
    parser.add_argument("--ready-output", default=None,
                        help="куда писать список готовых клипов Twitch без признаков "
                             "момента — им признаки соберут по записи стрима (по умолчанию "
                             "cache/ml/beta_ready_clips.csv)")
    parser.add_argument("--with-lab", action="store_true",
                        help="положить в тот же файл ручную разметку лаборатории")
    parser.add_argument("--lab-db", default=os.path.join(CACHE_DIR, "peakclip.sqlite3"),
                        help="лабораторная SQLite с ручной разметкой — только для --with-lab")
    defaults = Options()
    for name, what in (("download", "«скачал» без оценки"),
                       ("delete", "«удалил» без оценки и скачивания")):
        default = getattr(defaults, f"{name}_label")
        parser.add_argument(f"--{name}-label", type=int, choices=range(4), default=default,
                            help=f"метка 0–3: {what} (по умолчанию {default})")
    for name, what in (("rating", "строки по оценке"), ("download", "«скачал» без оценки"),
                       ("delete", "«удалил» без оценки и скачивания")):
        default = getattr(defaults, f"{name}_weight")
        parser.add_argument(f"--{name}-weight", type=_weight, default=default,
                            help=f"вес: {what}, 0–1, 0 — не учитывать (по умолчанию {default})")
    parser.add_argument("--production-reasons", type=_reasons,
                        default=",".join(sorted(PRODUCTION_REASONS)),
                        help="причины про изготовление клипа, а не про момент; "
                             "пустая строка — верить каждой оценке")
    args = parser.parse_args(argv)
    if args.per_vote and args.with_lab:
        parser.error("--per-vote — голоса беты для сравнения моделей; лаборатории в них нет")
    args.output = args.output or os.path.join(
        CACHE_DIR, "ml", "beta_votes.csv" if args.per_vote else "beta_labels.csv")
    args.ready_output = args.ready_output or os.path.join(CACHE_DIR, "ml", "beta_ready_clips.csv")
    options = Options(rating_weight=args.rating_weight,
                      download_weight=args.download_weight,
                      delete_weight=args.delete_weight,
                      download_label=args.download_label,
                      delete_label=args.delete_label,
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
        if reason == "no_features":
            shown = report.lost_jobs[:5]
            line += f" (прогоны: {', '.join(shown)}{', …' if len(report.lost_jobs) > 5 else ''})"
        yield line


def print_report(report, rows, lab_count=None, overlap=0):
    lost = sum(report.lost.values())
    print(f"Бета в Postgres: оценок {report.source['rating']}, "
          f"скачиваний {report.source['download']}, удалений {report.source['delete']}")
    ready = sum(report.ready.values())
    print(f"Голосов «человек × клип»: {report.matched + ready + lost} — легли в набор "
          f"{report.matched}, " + (f"готовых клипов отложено {ready}, " if ready else "")
          + f"не выгружены {lost}" + (":" if lost else ""))
    for line in _lost_lines(report):
        print(line)
    if ready:
        linked = sum(bool(row["stream_vod_id"]) for row in report.ready_rows)
        parts = ([f"оценок {report.ready['rating']}"] if report.ready["rating"] else []) + (
            [f"сигналов без оценки {report.ready['signal']}"] if report.ready["signal"] else [])
        print(f"Готовые клипы Twitch без признаков момента: {', '.join(parts)} — в обучение "
              f"не идут, пока признаки не собраны по записи стрима; запись известна у "
              f"{linked} из {len(report.ready_rows)}")
    graded = len(rows) - report.rows["invalid"]
    vods = len({row["vod_id"] for row in rows})
    print(f"Строк: {len(rows)} на {vods} записях — по оценке {report.rows['rating']}, "
          f"по скачиванию {report.rows['download']}, по удалению {report.rows['delete']}, "
          f"invalid {report.rows['invalid']} (клип сломан или оценка не про момент)")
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
          f"звук и речь {report.features['media']}, перемотки {report.features['replay']}; "
          f"из базы воркера (прогон без пула в результате) {report.features['lab']}")
    if report.roles:
        print("На записях с ролью в лаборатории (обучение отрежет их само): " + ", ".join(
            f"{role} {count}" for role, count in sorted(report.roles.items())))
    if lab_count is not None:
        print(f"Ручная разметка лаборатории — строк: {lab_count}; моментов и там, и в бете: "
              f"{overlap} — загрузчик возьмёт лабораторную")


def vote_summary(rows):
    """Средняя метка явных оценок по модели прогона и тому, кто поставил момент:
    {(модель, кто поставил): (средняя, голосов)}. Сигналы сюда не идут — у них
    своя шкала доверия (вес), а сравнивать модели честнее по словам людей."""
    labels = defaultdict(list)
    for row in rows:
        if row["label_from"] == "rating":
            labels[row["model_track"] or "—", row["picked_by"]].append(row["label"])
    return {key: (sum(values) / len(values), len(values))
            for key, values in sorted(labels.items())}


def print_votes(report, rows):
    lost = sum(report.lost.values())
    print(f"Голосов «человек × клип прогона»: {report.matched + lost} — в файле "
          f"{report.matched}, не выгружены {lost}" + (":" if lost else ""))
    for line in _lost_lines(report):
        print(line)
    print(f"По оценке {report.rows['rating']}, invalid {report.rows['invalid']}, "
          f"по скачиванию {report.rows['download']}, по удалению {report.rows['delete']}")
    summary = vote_summary(rows)
    if summary:
        print("Средняя метка оценок по модели прогона · кто поставил момент:")
        for (track, picked), (mean, count) in summary.items():
            print(f"  {track} · {picked}: {mean:.2f} ({count})")
        print("  Модели сравнивают по picked_by=model: клипы, поставленные человеком "
              "или дорезкой, о модели не говорят.")


def main(argv=None):
    args, options = parse(argv)
    if not settings.database_url:
        print("Не задан PEAKCLIP_DATABASE_URL — оценок беты в этой установке нет")
        return 1
    base = roles = None
    if args.with_lab:
        if not os.path.isfile(args.lab_db):
            print(f"Лабораторной базы нет: {args.lab_db} — смешивать не с чем. "
                  "Укажите --lab-db. Файл не писался.")
            return 1
        base = LabBase(args.lab_db)
        try:
            roles = lab_roles(base)
        except sqlite3.Error as exc:
            print(f"{args.lab_db} не открылась как лабораторная база ({exc}). "
                  "Файл не писался.")
            return 1

    ratings, events, gone = load_beta()
    if not ratings and not events:
        print("Оценок и сигналов беты пока нет — выгружать нечего, файл не писался")
        return 0
    if args.per_vote:
        rows, report = build_votes(ratings, events, options, gone)
        if not rows:
            print_votes(report, rows)
            print("Ни один голос не лёг в таблицу — файл не писался")
            return 1
        write(args.output, rows, VOTE_FIELDS)
        print_votes(report, rows)
        print(f"Записано: {args.output} — голоса для сравнения моделей; "
              "это не обучающий набор")
        return 0
    rows, report = build(ratings, events, options, gone, roles)
    if report.ready_rows:
        write(args.ready_output, report.ready_rows, READY_FIELDS)
    if not rows:
        print_report(report, rows)
        if report.ready_rows:
            print(f"Список готовых клипов: {args.ready_output}")
        print("Ни одна оценка не дала строки набора — файл не писался")
        return 1

    manual, overlap = None, 0
    if base is not None:
        manual = lab_rows(base)
        known = {(row["vod_id"], row["candidate_id"]) for row in manual}
        overlap = sum((row["vod_id"], row["candidate_id"]) in known for row in rows)
    write(args.output, (manual or []) + rows)
    print_report(report, rows, None if manual is None else len(manual), overlap)
    print(f"Записано: {args.output} — label_source={BETA_SOURCE}; загрузчик обучения берёт "
          "этот источник только с include_weak=True")
    if report.ready_rows:
        print(f"Список готовых клипов: {args.ready_output} — это не обучающий набор")
    return 0


if __name__ == "__main__":
    sys.exit(main())
