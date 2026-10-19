"""Пул моментов прогона: откуда дорезка и замена берут новые клипы.

План управления клипами, этап 4. Прогон находит моментов больше, чем режет
(Twitch: candidate_count, по умолчанию 20 на 5 клипов), и сохраняет их в
`result.candidates`. Новый клип берётся отсюда — без нового скана записи.

Что уже занято и не предлагается снова:

    моменты живых клипов набора;
    `result.rejected` — моменты удалённых и заменённых клипов (clip_manage);
    `busy` — моменты операций дорезки, которые режутся прямо сейчас.

Пул кончился — он расширяется (`widen`), один раз на выбор:

    Twitch      — пересчёт по чату из кэша с вдвое большим пулом;
    YouTube     — вдвое больше точек карты перемоток (или глав, или сетки);
    «подряд»    — следующие части, с конца последней.

Новые моменты бывают слабее нарезанных — они помечаются `widened`, и
страница честно об этом говорит.

Модуль не знает ни базы, ни очереди: на вход — запись прогона, на выход —
моменты. Анализаторы передаются параметрами, чтобы тест мог подменить их без
сети.
"""
import json
import shutil
import tempfile

MAX_PUBLIC_MOMENTS = 100
CHAT_SAMPLE = 5
# Сколько моментов добавить в пул за одно расширение: вдвое больше, чем было,
# но не меньше пяти — у маленького пула удвоение почти ничего не даёт.
MIN_WIDEN_STEP = 5


class PoolError(Exception):
    """Выбрать момент нельзя. `code` — для интерфейса (pool_exhausted, …)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def is_single_clip(result, params=None):
    """Нарезка готового Twitch Clip: момент один, и других у записи нет."""
    if (params or {}).get("mode") == "clip":
        return True
    pool = result.get("candidates") or []
    return bool(pool) and all(c.get("mode") == "clip" for c in pool)


def is_sequential(result, params=None):
    if (params or {}).get("mode") == "sequential":
        return True
    pool = result.get("candidates") or []
    return bool(pool) and all(c.get("mode") == "sequential" for c in pool)


def strength(candidate):
    """Сила момента — чем больше, тем раньше его предлагать.

    У YouTube это балл карты перемоток, у Twitch — ранг всплеска чата. Пул
    YouTube без умного отбора сохранён по времени, а не по силе, поэтому
    порядок в списке силой не считается.
    """
    replay = candidate.get("replay") or {}
    for value in (replay.get("score"), candidate.get("rank_score"), candidate.get("z")):
        try:
            if value is not None:
                return float(value)
        except (TypeError, ValueError):
            continue
    return 0.0


def _span(candidate):
    try:
        start = float(candidate.get("clip_start"))
        end = float(candidate.get("clip_end"))
    except (TypeError, ValueError):
        event = float(candidate.get("event_seconds") or 0)
        start, end = event - 15, event + 15
    return start, end


def taken_ids(result, busy=()):
    """Моменты, которые предлагать нельзя: в наборе, отвергнутые, в работе."""
    ids = {str(c.get("candidate_id")) for c in result.get("clips") or [] if c.get("candidate_id")}
    ids.update(str(cid) for cid in result.get("rejected") or [] if cid)
    ids.update(str(cid) for cid in busy or () if cid)
    return ids


def remaining(result, busy=(), params=None):
    """Свободные моменты пула в порядке, в котором их предлагать."""
    taken = taken_ids(result, busy)
    pool = [c for c in result.get("candidates") or []
            if c.get("candidate_id") and str(c["candidate_id"]) not in taken]
    if is_sequential(result, params):
        return sorted(pool, key=lambda c: int(c.get("part_number") or 0))
    order = {id(c): i for i, c in enumerate(pool)}
    return sorted(pool, key=lambda c: (-strength(c), order[id(c)]))


def _overlaps(candidate, known, gap=15.0):
    start, end = _span(candidate)
    event = float(candidate.get("event_seconds") or (start + end) / 2)
    for other in known:
        o_start, o_end = _span(other)
        o_event = float(other.get("event_seconds") or (o_start + o_end) / 2)
        if (start < o_end and end > o_start) or abs(event - o_event) < gap:
            return True
    return False


def fresh(candidates, known, by_id=True):
    """Кандидаты, которых ещё нет в пуле: ни по идентификатору, ни по времени.

    По времени — потому что пересчёт может чуть сдвинуть пик (уточнение
    всплеска чата), и тот же момент пришёл бы под новым идентификатором.
    `by_id=False` — идентификаторы находок ничего не значат (у YouTube это
    порядковый номер пересчёта: его «номер 0» — уже другой момент).
    """
    known = list(known)
    ids = {str(c.get("candidate_id")) for c in known} if by_id else set()
    out = []
    for candidate in candidates or []:
        if str(candidate.get("candidate_id")) in ids or _overlaps(candidate, known + out):
            continue
        out.append(candidate)
    return out


def _widen_target(pool):
    return len(pool) + max(len(pool), MIN_WIDEN_STEP)


def _next_parts(result, params, duration):
    """«Подряд»: следующие части с конца последней — по реальной границе
    нарезанного клипа (render_window), а не по расчётной."""
    from youtube_analyzer import get_sequential_moments

    pool = result.get("candidates") or []
    ends = [_span(c)[1] for c in pool]
    for clip in result.get("clips") or []:
        version = clip.get("clip_version") or {}
        if isinstance(version, str):
            try:
                version = json.loads(version)
            except ValueError:
                version = {}
        window = (version.get("render_window") if isinstance(version, dict) else None) or {}
        if window.get("end") is not None:
            ends.append(float(window["end"]))
    start = max(ends) if ends else float(params.get("seq_start") or 0)
    if duration and start >= float(duration) - 1:
        return []
    count = max(int(params.get("top") or 0), MIN_WIDEN_STEP)
    parts = get_sequential_moments(start, float(params.get("max_duration") or 45), count,
                                   total_duration=duration)
    last = max([int(c.get("part_number") or 0) for c in pool] or [0])
    for i, part in enumerate(parts, 1):
        part["part_number"] = last + i
    return parts


def widen(result, params, url, platform, vod_id, *, duration=None,
          twitch_scan=None, youtube_scan=None):
    """Новые моменты для пула (уже без повторов) — или []. Пул не меняет:
    дописывает их в запись прогона тот, кто держит её блокировку."""
    params = params or {}
    if is_single_clip(result, params):
        return []
    pool = list(result.get("candidates") or [])
    target = _widen_target(pool)

    if is_sequential(result, params):
        found = _next_parts(result, params, duration)
        prefix = f"{vod_id}-yt-s"
    elif platform in {"twitch", "kick"}:
        if twitch_scan is None:
            if platform == "kick":
                from kick_analyzer import analyze_kick_vod as twitch_scan
            else:
                from analyzer import analyze_twitch_vod as twitch_scan
        # Анализатор пишет график и списки в папку: это рабочая папка, а не
        # папка прогона — иначе он перезаписал бы график, который видит человек.
        scratch = tempfile.mkdtemp(prefix="peakclip_widen_")
        try:
            found = twitch_scan(
                url, top_k=target,
                ignore_start=int(params.get("ignore_start") or 300),
                ignore_end=int(params.get("ignore_end") or 0),
                delay_compensation=int(params.get("delay_compensation") or 15),
                refine=bool(params.get("refine", True)),
                output_dir=scratch, use_cache=True, preview_count=0) or []
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        prefix = None   # у Twitch идентификатор свой и устойчивый (хэш пика)
    else:
        if youtube_scan is None:
            from youtube_analyzer import get_heatmap_moments as youtube_scan
        found = youtube_scan(
            url, top_k=target, window_seconds=15, output_dir=None,
            max_duration=float(params.get("max_duration") or 45),
            ignore_start=int(params.get("ignore_start") or 300),
            ignore_end=int(params.get("ignore_end") or 0),
            use_cache=True, pool_size=target) or []
        prefix = f"{vod_id}-yt-w"

    new = fresh(found, pool, by_id=prefix is None)
    if prefix:
        # Номер у YouTube — порядковый, и после пересчёта «номер 0» был бы
        # уже другим моментом. Новым — свои номера, продолжающие пул.
        taken = {str(c.get("candidate_id")) for c in pool}
        n = 0
        for candidate in new:
            n += 1
            while f"{prefix}{n}" in taken:
                n += 1
            candidate["candidate_id"] = f"{prefix}{n}"
    for candidate in new:
        candidate["widened"] = True
        candidate.setdefault("vod_id", vod_id)
    return new


def pick(result, busy=(), params=None, candidate_id=None, widen_fn=None):
    """(момент, новые моменты пула). Ручной выбор — только из свободных.

    `widen_fn()` вызывается не больше одного раза и только если свободных нет;
    его находки возвращаются вторым значением, чтобы вызывающий дописал их
    в пул прогона.
    """
    rest = remaining(result, busy, params)
    if candidate_id is not None:
        chosen = next((c for c in rest if str(c.get("candidate_id")) == str(candidate_id)), None)
        if chosen is None:
            raise PoolError("moment_unavailable",
                            "Этот момент уже занят или его нет в прогоне")
        return chosen, []
    if rest:
        return rest[0], []
    added = list(widen_fn() or []) if widen_fn else []
    if added:
        widened = {**result, "candidates": list(result.get("candidates") or []) + added}
        rest = remaining(widened, busy, params)
        if rest:
            return rest[0], added
    raise PoolError("pool_exhausted", "Больше моментов в записи нет")


def public_moment(candidate, params=None):
    """Момент для панели выбора: только то, что человеку нужно увидеть."""
    replay = candidate.get("replay") or {}
    start, end = _span(candidate)
    chat = [str(m.get("text") or "") for m in candidate.get("chat_messages") or []
            if isinstance(m, dict) and m.get("text")]
    return {
        "candidate_id": candidate.get("candidate_id"),
        "time": candidate.get("time"),
        "event_seconds": candidate.get("event_seconds"),
        "clip_start": start,
        "clip_end": end,
        "strength": round(strength(candidate), 4),
        "z": candidate.get("z"),
        "replay_percentile": replay.get("value_percentile"),
        "part_number": candidate.get("part_number"),
        "chapter_title": candidate.get("chapter_title"),
        "chat": chat[:CHAT_SAMPLE],
        "widened": bool(candidate.get("widened")),
    }


def public_remaining(result, busy=(), params=None):
    return [public_moment(c, params) for c in remaining(result, busy, params)][:MAX_PUBLIC_MOMENTS]
