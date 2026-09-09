"""Independent public reference discovery. No labels or candidate ranks are read.

This audit collector deliberately keeps unknown offsets as None. It does not
use the production weak-label collector's missing-offset-to-zero conversion.
"""
from __future__ import annotations

import json
import math
import re
from urllib.parse import urlparse
from datetime import datetime, timezone
from pathlib import Path

import requests

GQL_URL = "https://gql.twitch.tv/gql"
PUBLIC_HEADERS = {"Client-Id": "kimne78kx3ncx6brgo4mv6wki5h1ko"}
QUERY = """
query AuditPublicVideoClips($videoID: ID!, $after: Cursor, $first: Int!) {
  video(id: $videoID) {
    id title lengthSeconds createdAt owner { login }
    clips(first: $first, after: $after) {
      edges { cursor node {
        id slug title videoOffsetSeconds durationSeconds viewCount createdAt
        curator { login } game { name }
      } }
      pageInfo { hasNextPage }
    }
  }
}
"""


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n", encoding="utf-8")


def write_jsonl(path, rows):
    Path(path).write_text("".join(json.dumps(row, ensure_ascii=False, allow_nan=False)
                                 + "\n" for row in rows), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8-sig").splitlines()
            if line.strip()]


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 else None
    except (TypeError, ValueError):
        return None


def clock_time(seconds):
    if seconds is None:
        return "не установлен"
    seconds = int(float(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def safe_text(value):
    # External titles are data, not Markdown or instructions.
    return re.sub(r"[\r\n|<>\[\]*`#]", " ", str(value or "")).strip()


def collect_vod(vod_id, destination, session=None, max_pages=100):
    """Save every response; partial/error never means there were no clips.

    Only public requests are made. Authentication/integrity/rate-limit errors
    stop this collection; there is no challenge bypass or credential lookup.
    """
    if not str(vod_id).isdigit():
        raise ValueError("vod_id must be numeric")
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    session = session or requests.Session()
    result = {"vod_id": str(vod_id), "fetched_at": utc_now(), "status": "partial",
              "complete": False, "clips": [], "error": "", "vod_available": False}
    cursor, seen_cursors, clips = None, set(), {}
    try:
        for page in range(max_pages):
            response = session.post(GQL_URL, headers=PUBLIC_HEADERS,
                                    json={"query": QUERY, "variables": {
                                        "videoID": str(vod_id), "after": cursor, "first": 100}},
                                    timeout=30)
            response.raise_for_status()
            body = response.json()
            write_json(destination / f"page_{page:04d}.json", body)
            if body.get("errors"):
                raise RuntimeError(str(body["errors"]))
            video = (body.get("data") or {}).get("video")
            if not video:
                raise RuntimeError("VOD unavailable in public Twitch metadata")
            if (video.get("owner") or {}).get("login", "").casefold() != "buster":
                raise RuntimeError("VOD owner is not buster; excluded")
            result.update(title=video.get("title"), duration=number(video.get("lengthSeconds")),
                          created_at=video.get("createdAt"), broadcaster="buster", vod_available=True)
            connection = video.get("clips")
            if not isinstance(connection, dict) or "edges" not in connection:
                raise RuntimeError("Missing clips connection; not an empty result")
            for edge in connection["edges"]:
                node = edge.get("node") or {}
                slug = node.get("slug")
                if not slug or not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
                    continue
                start, duration = number(node.get("videoOffsetSeconds")), number(node.get("durationSeconds"))
                clips[slug] = {
                    "slug": slug, "source_url": f"https://www.twitch.tv/buster/clip/{slug}",
                    "title": node.get("title", ""), "vod_id": str(vod_id),
                    "source_start": start,
                    "source_end": start + duration if start is not None and duration else None,
                    "view_count": int(number(node.get("viewCount")) or 0),
                    "created_at": node.get("createdAt"),
                    "category": (node.get("game") or {}).get("name", ""),
                    "curator": (node.get("curator") or {}).get("login", ""),
                }
            more = (connection.get("pageInfo") or {}).get("hasNextPage")
            if more is False:
                result.update(status="ok", complete=True)
                break
            edges = connection["edges"]
            cursor = edges[-1].get("cursor") if edges else None
            if not cursor or cursor in seen_cursors or more is not True:
                raise RuntimeError("Incomplete/repeated pagination")
            seen_cursors.add(cursor)
        if not result["complete"]:
            result["error"] = "Page budget exhausted; discovery is incomplete"
    except (requests.RequestException, ValueError, RuntimeError) as exc:
        result.update(status="partial" if clips else "error", error=str(exc))
    result["clips"] = sorted(clips.values(), key=lambda clip: (-clip["view_count"], clip["slug"]))
    write_json(destination / "snapshot.json", result)
    return result


def shortlist(snapshots, per_vod=6):
    """View-prioritized proposals, never automatic quality labels.

    Heavily overlapping source clips are held in the reserve pool, not asserted
    to be the same event. Human event identity is still required at confirmation.
    """
    if not 1 <= per_vod <= 8:
        raise ValueError("per_vod must be between 1 and 8")
    proposals = []
    for snapshot in snapshots:
        selected = []
        for clip in sorted(snapshot["clips"], key=lambda c: (-c["view_count"], c["slug"])):
            start, end = clip["source_start"], clip["source_end"]
            if start is None or end is None or end <= start:
                continue
            if snapshot.get("duration") and end > snapshot["duration"]:
                continue
            if any(max(0, min(end, other["source_end"]) - max(start, other["source_start"]))
                   / min(end - start, other["source_end"] - other["source_start"]) >= 0.5
                   for other in selected):
                continue
            selected.append(clip)
            if len(selected) == per_vod:
                break
        for clip in selected:
            proposals.append({
                "reference_id": f"buster-{len(proposals) + 1:03d}",
                "broadcaster": "buster", "cohort": "independent", "event_id": None,
                "vod_id": clip["vod_id"], "vod_title": snapshot.get("title", ""),
                "source_url": clip["source_url"], "title": clip["title"],
                "category": clip["category"], "source_start": clip["source_start"],
                "source_end": clip["source_end"], "view_count": clip["view_count"],
                "mapping_status": "twitch_metadata", "vod_available": snapshot["vod_available"],
                "discovery_complete": snapshot.get("complete", False),
                "discovery_source": clip.get("discovery_source", "public VOD clips (may be chronological prefix)"),
                "event_seconds": None, "required_start": None, "required_end": None,
                "relevance": None, "confirmed_by_user": False, "mapping_confirmed": False,
                "match_review": None, "note": "",
            })
    return proposals


CLIP_QUERY = """
query AuditPublicClip($slug: ID!) {
  clip(slug: $slug) {
    id slug title durationSeconds videoOffsetSeconds viewCount createdAt
    broadcaster { login } curator { login } game { name }
    video { id title lengthSeconds createdAt owner { login } }
  }
}
"""


def collect_listing_links(listing_urls, destination, session=None):
    """Supplement via publicly displayed catalog links, not blocked pagination.

    Stored HTML is untrusted evidence only. It is never rendered or executed.
    Missing/unavailable clip-to-VOD mappings stay in unresolved.json.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    session = session or requests.Session()
    slugs, snapshots, unresolved = {}, {}, []
    for index, url in enumerate(listing_urls):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "streammetrix.com" or parsed.path != "/channels/tw/buster":
            raise ValueError("Only the public StreamMetrix Buster catalog is supported")
        try:
            response = session.get(url, timeout=30)
            response.raise_for_status()
            (destination / f"listing_{index}.html").write_text(response.text, encoding="utf-8")
            matches = re.findall(r'https://(?:www\.)?twitch\.tv/[^/"\s]+/clip/([A-Za-z0-9_-]+)', response.text)
            for slug in matches:
                slugs.setdefault(slug, url)
            if not matches:
                unresolved.append({"source_url": url, "reason": "No public clip links in response"})
        except requests.RequestException as exc:
            unresolved.append({"source_url": url, "reason": str(exc)})
    for slug, listing in slugs.items():
        source_url = f"https://www.twitch.tv/buster/clip/{slug}"
        try:
            response = session.post(GQL_URL, headers=PUBLIC_HEADERS,
                                    json={"query": CLIP_QUERY, "variables": {"slug": slug}}, timeout=30)
            response.raise_for_status()
            body = response.json()
            write_json(destination / f"clip_{slug}.json", body)
            if body.get("errors"):
                raise ValueError(str(body["errors"]))
            clip = (body.get("data") or {}).get("clip")
            if not clip or (clip.get("broadcaster") or {}).get("login", "").casefold() != "buster":
                raise ValueError("Clip unavailable or not by buster")
            video = clip.get("video") or {}
            start, duration = number(clip.get("videoOffsetSeconds")), number(clip.get("durationSeconds"))
            if not str(video.get("id", "")).isdigit() or start is None or not duration:
                raise ValueError("Source VOD/offset/duration unresolved")
            vod_id = str(video["id"])
            snapshot = snapshots.setdefault(vod_id, {
                "vod_id": vod_id, "fetched_at": utc_now(), "status": "public_catalog_subset",
                "complete": False, "clips": [], "error": "Public catalog subset, not all clips in the VOD",
                "vod_available": True, "broadcaster": "buster", "duration": number(video.get("lengthSeconds")),
                "title": video.get("title", ""), "created_at": video.get("createdAt"),
            })
            snapshot["clips"].append({
                "slug": slug, "source_url": source_url, "title": clip.get("title", ""),
                "vod_id": vod_id, "source_start": start, "source_end": start + duration,
                "view_count": int(number(clip.get("viewCount")) or 0), "created_at": clip.get("createdAt"),
                "category": (clip.get("game") or {}).get("name", ""),
                "curator": (clip.get("curator") or {}).get("login", ""), "discovery_source": listing,
            })
        except (requests.RequestException, ValueError) as exc:
            unresolved.append({"source_url": source_url, "listing": listing, "reason": str(exc)})
    write_json(destination / "unresolved.json", unresolved)
    write_json(destination / "collection.json", list(snapshots.values()))
    return list(snapshots.values())


def review_markdown(rows, snapshots):
    lines = ["# Независимые клипы Бустера — на подтверждение", "",
             "Это предложения, не готовый эталон. Оценки чата и модели здесь не показаны.", "",
             "Открой клип и поставь 0 / 1 / 2 / 3 / invalid. Для троек также нужны время самого "
             "события и минимальные начало/конец с понятной подводкой и развязкой. Все времена — "
             "в исходном VOD, не в плеере короткого клипа. Можно ответить в чате списком ID; "
             "непонятные таймкоды уточним отдельно. Совпадающие события пометь как дубликаты.", "",
             "Пример ответа (не оценка реального клипа): `buster-001: 3, событие 1:02:15, "
             "нужно 1:02:05–1:02:33`. Для остальных достаточно ID и оценки.", "",
             "Просмотры использованы только для подготовки предложений. Метаданные подтверждают "
             "привязку к VOD, но не качество, точку события или достаточность границ.", ""]
    for snapshot in snapshots:
        vod_id = snapshot["vod_id"]
        lines += [f"## {safe_text(snapshot.get('title', vod_id))} — VOD {vod_id}", "",
                  f"Сбор: {snapshot['status']}; публичных клипов: {len(snapshot['clips'])}.", ""]
        if snapshot.get("error"):
            lines += [f"Ограничение: {safe_text(snapshot['error'])}", ""]
        known_ends = [c["source_end"] for c in snapshot["clips"] if c.get("source_end") is not None]
        if known_ends and snapshot.get("duration"):
            lines += [f"Самый поздний полученный клип: {clock_time(max(known_ends))}; "
                      f"длительность VOD: {clock_time(snapshot['duration'])}. "
                      "Неполный каталог нельзя считать подборкой лучших за весь стрим.", ""]
        for row in [r for r in rows if r["vod_id"] == vod_id]:
            start, end = row["source_start"], row["source_end"]
            lines += [f"- **{row['reference_id']}** — [{safe_text(row['title'])}]({row['source_url']}) · "
                      f"{clock_time(start)}–{clock_time(end)} · "
                      f"[контекст в VOD](https://www.twitch.tv/videos/{vod_id}?t={int(max(0, start - 15))}s) · "
                      f"{safe_text(row['category'])}", ""]
    lines += ["Подтверждённых троек пока нет. Не запускаем архитектурные выводы до проверки эталона.", ""]
    return "\n".join(lines)


def write_review_packet(destination, rows, snapshots):
    destination = Path(destination)
    (destination / "REVIEW_RU.md").write_text(review_markdown(rows, snapshots), encoding="utf-8")
    priority = sorted(rows, key=lambda r: (-r.get("view_count", 0), r["reference_id"]))[:30]
    vods = {r["vod_id"] for r in priority}
    packet = review_markdown(priority, [s for s in snapshots if s["vod_id"] in vods])
    packet = packet.replace("Это предложения, не готовый эталон.",
                            f"Первая партия: {len(priority)} предложений; ещё {len(rows) - len(priority)} в резерве. "
                            "Начни с этой партии. Это предложения, не готовый эталон.", 1)
    (destination / "START_HERE_RU.md").write_text(packet, encoding="utf-8")
