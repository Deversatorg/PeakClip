"""Generate a factual project status from SQLite and the model registry."""
from __future__ import annotations

import json
import os
from collections import Counter
from datetime import datetime, timezone

from ml_inference import read_registry, registry_path
from graded_evaluation import build_validation_summary
from storage import PeakclipStore


def _latest_report(ml_root):
    reports = []
    if os.path.isdir(ml_root):
        for root, _dirs, files in os.walk(ml_root):
            if "report.json" in files:
                path = os.path.join(root, "report.json")
                reports.append((os.path.getmtime(path), path))
    if not reports:
        return None
    path = max(reports)[1]
    try:
        with open(path, encoding="utf-8") as handle:
            report = json.load(handle)
        return {
            "path": path, "experiment_id": report.get("experiment_id"),
            "status": report.get("status"), "metrics": report.get("metrics", {}),
            "dataset": report.get("dataset", {}), "gate": report.get("gate", {}),
        }
    except (OSError, ValueError):
        return {"path": path, "error": "unreadable report"}


def build_audit(store=None, ml_root=None):
    store = store or PeakclipStore()
    ml_root = ml_root or os.path.join(os.path.dirname(store.path), "ml")
    media, twitch = Counter(), Counter()
    transcript_rows = 0
    with store.connect() as db:
        feature_rows = db.execute("SELECT features_json FROM candidates").fetchall()
        run_status = {
            row["status"]: row["count"] for row in db.execute(
                "SELECT status, COUNT(*) AS count FROM candidate_runs GROUP BY status"
            )
        }
    for row in feature_rows:
        features = json.loads(row["features_json"] or "{}")
        media[features.get("media_status") or "missing"] += 1
        transcript_rows += bool(features.get("transcript_text"))
        context = features.get("twitch") or {}
        twitch[context.get("collection_status") or ("complete" if context.get("collection_complete") else "missing")] += 1
    registry = read_registry(ml_root) or {}
    registry.pop("_registry_path", None)
    stats = store.annotation_stats()
    roles = store.vod_roles()
    active = {
        mode: {
            "experiment_id": entry.get("active_experiment_id"),
            "feature_set": entry.get("feature_set"),
            "deployment_eligible": bool(entry.get("deployment_eligible")),
            "trained_vods": len(entry.get("trained_vod_ids", [])),
        }
        for mode, entry in (registry.get("models") or {}).items()
    }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "database_path": os.path.abspath(store.path),
        "model_registry_path": registry_path(ml_root),
        "counts": stats,
        "run_status": run_status,
        "vod_roles": roles,
        "context": {
            "media_status": dict(sorted(media.items())),
            "transcript_candidates": transcript_rows,
            "twitch_status": dict(sorted(twitch.items())),
        },
        "models": {
            "active": active,
            "staged_v3": registry.get("staged_v3"),
            "latest_report": _latest_report(ml_root),
        },
        "validation_review": build_validation_summary(store),
        "not_used_in_graded_v3": [
            "Twitch Clips", "weak labels", "Ollama", "Telegram lore",
            "manual notes", "external URLs", "streamer_id as a numeric feature",
        ],
    }


def audit_markdown(audit):
    counts = audit["counts"]
    validation = audit["validation_review"]
    lines = [
        "# Peakclip: проверяемый статус проекта", "",
        f"Сгенерировано: `{audit['generated_at']}`", "",
        "## Единый источник истины", "",
        f"- SQLite: `{audit['database_path']}`",
        f"- Model registry: `{audit['model_registry_path']}`",
        f"- Runs: {counts['runs']}; candidates: {counts['candidates']}; "
        f"annotations: {counts['annotations']}; VOD с оценками: {counts['vods']}.",
        f"- Graded 0–3: `{json.dumps(counts['grades'], ensure_ascii=False)}`; "
        f"invalid: {counts['invalid']}; known viral: {counts['known_viral']}.",
        f"- Старые verdict: `{json.dumps(counts['legacy'], ensure_ascii=False)}`.",
        "", "## Роли VOD", "",
        "| VOD | Роль | Примечание |", "|---|---|---|",
    ]
    for row in audit["vod_roles"]:
        lines.append(f"| {row['vod_id']} | {row['role']} | {row['note']} |")
    lines.extend([
        "", "## Доступность признаков", "",
        f"- Media status: `{json.dumps(audit['context']['media_status'], ensure_ascii=False)}`",
        f"- Кандидатов с текстом транскрипта: {audit['context']['transcript_candidates']}",
        f"- Twitch status: `{json.dumps(audit['context']['twitch_status'], ensure_ascii=False)}`",
        "", "## Модели", "",
    ])
    if audit["models"]["active"]:
        for mode, model in audit["models"]["active"].items():
            lines.append(
                f"- Active `{mode}`: `{model['experiment_id']}`, features "
                f"`{model['feature_set']}`, trained VOD: {model['trained_vods']}, "
                f"deployment gate: {model['deployment_eligible']}."
            )
    else:
        lines.append("- Активная ML-модель не зарегистрирована.")
    staged = audit["models"].get("staged_v3")
    lines.append(
        f"- Graded v3: `{staged.get('status')}` / `{staged.get('experiment_id')}`."
        if staged else (
            "- Graded v3 ещё не обучена: validation готова, нужны три новых training VOD."
            if validation["complete_for_v3"]
            else "- Graded v3 ещё не обучена: сначала нужны полные validation-аннотации."
        )
    )
    latest = audit["models"].get("latest_report") or {}
    staged_macro = (latest.get("metrics") or {}).get("macro") or {}
    if staged and latest.get("experiment_id") == staged.get("experiment_id"):
        numeric = (latest.get("gate") or {}).get("numeric", {})
        dataset = latest.get("dataset") or {}
        lines.extend([
            "", "### Последняя graded v3", "",
            f"- Training labels: {dataset.get('training_labels', '—')}; validation labels: "
            f"{dataset.get('validation_labels', '—')}.",
            f"- Числовой gate: `{numeric.get('passed')}`; проверки: "
            f"`{json.dumps(numeric.get('checks', {}), ensure_ascii=False)}`.",
            f"- Known-viral Recall@10 baseline/v3: "
            f"`{(latest.get('metrics') or {}).get('known_viral', {}).get('baseline')}` / "
            f"`{(latest.get('metrics') or {}).get('known_viral', {}).get('ml')}`; "
            f"худшая per-VOD потеря NDCG@10: "
            f"`{(latest.get('gate') or {}).get('worst_ndcg_at_10_drop')}`.",
        ])
        if staged_macro:
            lines.extend([
                "", "| Метод | NDCG@5 | NDCG@10 | Precision@10 | Recall@10 |",
                "|---|---:|---:|---:|---:|",
            ])
            for method in ("baseline", "heuristic", "ml_oof"):
                metrics = staged_macro.get(method, {})
                lines.append(
                    f"| {method} | {metrics.get('ndcg_at_5', 0):.3f} | "
                    f"{metrics.get('ndcg_at_10', 0):.3f} | "
                    f"{metrics.get('precision_at_10_strong', 0):.3f} | "
                    f"{metrics.get('recall_at_10', 0):.3f} |"
                )
    lines.extend(["", "## Зафиксированный validation-отчёт", ""])
    if validation["validation_vod_count"]:
        lines.extend([
            f"- Полностью размечено VOD: {validation['validation_vod_count']}; "
            f"готово для v3: {validation['complete_for_v3']}.",
            f"- A/B: `{json.dumps(validation['ab'], ensure_ascii=False)}`.",
            f"- Candidate misses: {validation['candidate_miss_count']}; "
            f"ranking misses: {validation['ranking_miss_count']}.",
            f"- Худшая разница ML − baseline по NDCG@10: "
            f"`{validation['worst_ml_ndcg_at_10_delta']}`.", "",
            "| Метод | NDCG@5 | NDCG@10 | Precision@10 | Recall@10 | Viral Recall@10 |",
            "|---|---:|---:|---:|---:|---:|",
        ])
        for method in ("baseline", "heuristic", "ml"):
            metrics = validation["macro"][method]
            values = [
                metrics["ndcg_at_5"], metrics["ndcg_at_10"],
                metrics["precision_at_10_strong"], metrics["recall_at_10_strong"],
                metrics["recall_at_10_known_viral"],
            ]
            rendered = ["—" if value is None else f"{value:.3f}" for value in values]
            lines.append(f"| {method} | {' | '.join(rendered)} |")
    else:
        lines.append("- Полных validation-review пока нет.")
    lines.extend(["", "## Намеренно не участвует в graded v3", ""])
    lines.extend(f"- {item}" for item in audit["not_used_in_graded_v3"])
    lines.extend(["", "## Следующий проверяемый шаг", ""])
    if staged and staged.get("status") == "awaiting_blind_validation":
        lines.extend([
            "1. Числовой gate v3 пройден; старые A/B-голоса не засчитываются.",
            "2. На `/compare` вслепую сравнить baseline и v3 на трёх validation VOD — без повторной оценки 0–3.",
            "3. После третьего голоса gate пересчитается автоматически.",
            "4. Только при двух победах v3 и отсутствии поражений использовать один новый VOD как test.",
        ])
    elif staged and staged.get("status") == "ready_for_test":
        lines.extend([
            "1. Числовой и новый слепой validation gate пройдены.",
            "2. Заморозить bundle и один раз проверить его на полностью новом VOD с ролью `test`.",
            "3. Не переносить validation/test в обучение и не заменять production baseline автоматически.",
        ])
    elif staged and staged.get("status") in {
        "numeric_validation_failed", "blind_validation_failed",
    }:
        lines.extend([
            f"1. Текущая v3 имеет статус `{staged.get('status')}` и не допускается к test.",
            "2. Разобрать per-VOD ошибки, известные вирусные моменты и дефицит оценок 3.",
            "3. Зафиксировать следующую гипотезу до нового обучения; не подбирать модель по test.",
            "4. Production baseline и active early-модель оставить без изменений.",
        ])
    elif validation["complete_for_v3"]:
        lines.extend([
            "1. Validation зафиксирована и не переносится в training.",
            "2. Разметить по 40 кандидатов на трёх новых VOD с ролью `training`.",
            "3. Запустить `python train_ranker.py --graded-v3 --experimental`.",
            "4. Только если v3 проходит gate, проверить её на одном новом VOD с ролью `test`.",
        ])
    else:
        lines.extend([
            "1. Полностью и вслепую оценить 40 кандидатов на каждом из трёх validation VOD.",
            "2. Зафиксировать baseline/current-ML отчёт без переобучения.",
            "3. Разметить три новых training VOD и обучить graded v3.",
            "4. Только после прохождения validation gate использовать один новый VOD как test.",
        ])
    lines.extend([
        "", "## Реализованный поток `/compare`", "",
        "```text",
        "VOD Бустера → 40 чатовых кандидатов → media/early признаки",
        "→ 40 кэшируемых 720p-превью → слепая оценка каждого по шкале 0–3",
        "→ слепой top-10 A/B → submit → раскрытие baseline/ML и full-pool метрики",
        "```", "",
        "- До submit API не возвращает mapping, названия алгоритмов, ranks или ML score.",
        "- Порядок карточек случаен, стабилен для run и восстанавливается после перезагрузки.",
        "- Черновик сохраняется после каждого действия; submit требует ответ по каждому готовому preview.",
        "- `invalid` исключается из обучения и используется для сломанного видео/звука.",
        "- Главная страница по-прежнему использует baseline; ML v3 там не активируется.",
        "", "## Схема разметки", "",
        "| relevance | Значение |", "|---:|---|",
        "| 0 | Плохой момент, публиковать не стоит |",
        "| 1 | Есть интересное, но клип слабый |",
        "| 2 | Хороший клип |",
        "| 3 | Очень сильный клип |", "",
        "Дополнительно хранятся типы момента, issue tags, `known_viral`, ссылка, "
        "правки границ ±30 секунд и заметка. Старые reject/approve мигрируют в 0/2 "
        "с весом 0.5; новые оценки имеют вес 1.0; skip не обучает модель.",
        "", "## Graded LightGBM v3", "",
        "- LambdaRank, `label_gain=[0,1,3,7]`, группировка по VOD.",
        "- Признаки: чат, акустика, статистики транскрипта, fold-local TF-IDF+SVD.",
        "- Validation/test исключаются loader-ом. Validation/test текст не участвует в словаре TF-IDF.",
        "- Twitch Clips, weak labels, Ollama, lore, заметки и URL не входят в v3.",
        "- Bundle содержит LightGBM, препроцессор и версионированную схему признаков.",
        "- Обученная v3 сохраняется как `staged_v3`; active early-модель не заменяется.",
        "", "Validation gate состоит из двух независимых ступеней. Сначала числовая: +0.05 "
        "среднего NDCG@10 к baseline; NDCG@10 выше heuristic; Precision@10 и "
        "known-viral Recall@10 не ниже baseline; худшая потеря одного VOD не ниже -0.10. "
        "Только после неё создаются три новые слепые baseline-v3 пары из уже готовых preview; "
        "финальный gate требует минимум две победы v3 и ни одного поражения. Старые A/B "
        "между baseline и предыдущей active-моделью не используются.",
        "", "## Команды", "",
        "Из каталога `phase0`:", "",
        "```powershell",
        "# Проверить расхождение двух cache без изменений",
        "python scripts/consolidate_cache.py",
        "# Сделать timestamped backup и применить идемпотентное слияние",
        "python scripts/consolidate_cache.py --apply",
        "# Перегенерировать этот Markdown и машиночитаемый JSON",
        "python scripts/audit_project.py",
        "# После полной разметки validation и training",
        "python train_ranker.py --graded-v3 --experimental",
        "# Ручной пересчёт gate (API делает это после каждого нового голоса)",
        "python train_ranker.py --finalize-validation",
        "# Ручной повтор финализации уже отправленного одноразового test",
        "python train_ranker.py --finalize-test RUN_ID",
        "```", "",
        "Native worktree автоматически использует канонический cache. Явно путь можно задать "
        "через `PEAKCLIP_CACHE_DIR`; Docker использует `PEAKCLIP_CACHE_HOST_DIR` и `/app/cache`.",
        "", "## API нового review", "",
        "- `POST /api/model-comparison/jobs` — создать full-pool run.",
        "- `GET /api/model-comparison/jobs/{job_id}` — прогресс и готовые карточки.",
        "- `GET /api/model-comparison/runs/{run_id}` — восстановить run.",
        "- `PUT /api/model-comparison/runs/{run_id}/draft` — autosave.",
        "- `POST /api/model-comparison/runs/{run_id}/submit` — атомарная разметка и reveal.",
        "- `POST /api/model-comparison/runs/{run_id}/missed-moments` — candidate-recall аудит.",
        "- `GET /api/graded-v3/validation` — новые слепые baseline-v3 пары без mapping/ranks.",
        "- `POST /api/graded-v3/validation/{comparison_id}/feedback` — неизменяемый A/B/tie и пересчёт gate.",
        "- `GET /api/data/status` — реальные пути и счётчики единого хранилища.",
        "",
    ])
    return "\n".join(lines)
