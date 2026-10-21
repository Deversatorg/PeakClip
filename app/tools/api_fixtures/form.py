"""Ответы остальных запросов формы (б2), через реальные маршруты TestClient.

Сеть площадок и наличие весов заменены детерминированными провайдерами;
валидация URL, права, фильтрация ответа и ошибки выполняются приложением.
"""
from contextlib import ExitStack

from .engine import scenario
from .jobs import DEV, admin


def add(route, name, status, run, *, area="system", notes=""):
    scenario(route, name, status, area=area, notes=notes)(run)


for name in ("guest", "owner", "unverified"):
    add("GET /api/auth/me", name, 401 if name == "guest" else 200,
        lambda w, name=name: (w.guest if name == "guest" else getattr(w, name).client).get("/api/auth/me"),
        area="auth")
    add("GET /api/account/quota", name, 401 if name == "guest" else 200,
        lambda w, name=name: (w.guest if name == "guest" else getattr(w, name).client).get("/api/account/quota"),
        area="account")

add("GET /api/account/quota", "admin_dev", 200,
    lambda w: admin(w).client.get("/api/account/quota", headers=DEV), area="account")
add("GET /api/account/quota", "user_dev", 200,
    lambda w: w.owner.client.get("/api/account/quota", headers=DEV), area="account")


def model(w, track, who, available):
    from api.routers import public
    class Ranker:
        def __init__(self, model_track):
            assert model_track == track

        def status(self):
            return {"available": available, "reason": "" if available else "Модель не установлена"}

    client = w.guest if who == "guest" else admin(w).client if who == "admin" else w.owner.client
    with w.patched(public, "LocalCandidateRanker", Ranker):
        return client.get("/api/model/status", params={"track": track}, headers=DEV if who != "guest" else {})


for track in ("active", "staged_v3"):
    for who in ("guest", "owner", "admin"):
        for available in (False, True):
            add("GET /api/model/status", f"{track}_{who}_{'ready' if available else 'missing'}", 200,
                lambda w, track=track, who=who, available=available: model(w, track, who, available),
                notes="LocalCandidateRanker.status заменён: фиксированное наличие модели; проверка прав настоящая.")
add("GET /api/model/status", "invalid_track", 422,
    lambda w: w.owner.client.get("/api/model/status?track=invalid"))


SOURCES = {
    "youtube": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "twitch": "https://www.twitch.tv/videos/2345678901",
    "twitch/clip": "https://clips.twitch.tv/FixtureClipSlug",
    "kick": "https://kick.com/fixture/videos/11111111-2222-4333-8444-555555555555",
}


def source(w, kind, case):
    from api.routers import public
    import utils
    import twitch_clip
    import kick_vod
    endpoint = "/api/twitch/clip-info" if kind == "twitch/clip" else f"/api/{kind}/info"
    data = {"id": "dQw4w9WgXcQ", "title": "Тестовая запись", "duration": 3600,
            "heatmap": [{"start_time": 0, "end_time": 30, "value": 0.8}],
            "audio_tracks": [{"language": "ru", "name": "Русский"}], "channel": "fixture"}

    def metadata(_url):
        if case == "upstream":
            error = twitch_clip.TwitchClipError if kind == "twitch/clip" else kick_vod.KickSourceError if kind == "kick" else RuntimeError
            raise error("Площадка временно недоступна")
        return data

    with ExitStack() as stack:
        stack.enter_context(w.patched(public, "fetch_youtube_metadata", metadata))
        stack.enter_context(w.patched(utils, "get_vod_info", lambda url: (metadata(url)["title"], metadata(url)["duration"])))
        stack.enter_context(w.patched(twitch_clip, "metadata", metadata))
        stack.enter_context(w.patched(kick_vod, "metadata", metadata))
        client = w.guest if case == "guest" else w.unverified.client if case == "unverified" else w.owner.client
        params = {} if case == "missing_url" else {"url": "https://example.com/wrong" if case == "invalid_url" else SOURCES[kind]}
        return client.get(endpoint, params=params)


for kind in SOURCES:
    endpoint = "/api/twitch/clip-info" if kind == "twitch/clip" else f"/api/{kind}/info"
    for case, status in (("ok", 200), ("guest", 401), ("unverified", 200),
                         ("invalid_url", 400), ("missing_url", 422), ("upstream", 502)):
        add(f"GET {endpoint}", case, status,
            lambda w, kind=kind, case=case: source(w, kind, case),
            notes="Метаданные площадки заменены фиксированным ответом или ошибкой; внешняя сеть не используется. Маршрут, авторизация и нормализация URL настоящие.")
