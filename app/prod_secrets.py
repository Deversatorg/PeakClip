"""Reject sample and weak credentials before a public Compose stack starts.

The migration service runs this before touching the database. Every publicly
reachable service depends on the successful migration through API readiness.
This module only reports variable names; secret values never enter logs.
"""
import os
import re
import sys
from urllib.parse import urlsplit


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_SAMPLE = "замените-на-случайную-строку"
_WEAK = {_SAMPLE, "peakclip", "password", "password123", "changeme", "admin"}
_SECRETS = (
    "POSTGRES_PASSWORD",
    "PEAKCLIP_REDIS_PASSWORD",
    "PEAKCLIP_METRICS_TOKEN",
    "PEAKCLIP_GRAFANA_PASSWORD",
)


def _host(value, bare=False):
    try:
        return (urlsplit("//" + value if bare else value).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def public_stack(env):
    """Local sample credentials are allowed only for localhost rehearsal."""
    site = _host(env.get("PEAKCLIP_SITE_ADDRESS", ""), bare=True)
    base = _host(env.get("PEAKCLIP_BASE_URL", ""))
    return any(host and host not in _LOCAL_HOSTS for host in (site, base))


def _twitch_irc_problems(env):
    login = env.get("PEAKCLIP_TWITCH_IRC_LOGIN") or ""
    token = env.get("PEAKCLIP_TWITCH_IRC_TOKEN") or ""
    if bool(login) != bool(token):
        return ["PEAKCLIP_TWITCH_IRC_LOGIN и PEAKCLIP_TWITCH_IRC_TOKEN: задайте обе переменные или оставьте обе пустыми"]
    if login and (not re.fullmatch(r"[A-Za-z0-9_]{4,25}", login) or
                  not re.fullmatch(r"[!-~]+", token.removeprefix("oauth:"))):
        return ["PEAKCLIP_TWITCH_IRC_LOGIN или PEAKCLIP_TWITCH_IRC_TOKEN: неверный формат"]
    return []


def secret_problems(env):
    problems = _twitch_irc_problems(env)
    if not public_stack(env):
        return problems
    values = {}
    for name in _SECRETS:
        value = (env.get(name) or "").strip()
        values[name] = value
        if len(value) < 24 or value.lower() in _WEAK or len(set(value)) < 8:
            problems.append(f"{name}: задайте отдельный случайный секрет длиной не менее 24 символов")
    for index, name in enumerate(_SECRETS):
        if values[name] and values[name] in (values[other] for other in _SECRETS[:index]):
            problems.append(f"{name}: не используйте секрет другого компонента")
    if values["PEAKCLIP_REDIS_PASSWORD"] and not re.fullmatch(
            r"[A-Za-z0-9._~-]+", values["PEAKCLIP_REDIS_PASSWORD"]):
        problems.append("PEAKCLIP_REDIS_PASSWORD: используйте только URL-safe символы без кодирования")
    if (env.get("PEAKCLIP_STORAGE_ENDPOINT") or "").strip().lower().rstrip("/") == "http://minio:9000":
        problems.append("PEAKCLIP_STORAGE_ENDPOINT: замените репетиционный MinIO")
    if (env.get("PEAKCLIP_STORAGE_ACCESS_KEY") or "").strip() in {"", "peakclip"}:
        problems.append("PEAKCLIP_STORAGE_ACCESS_KEY: задайте ключ выбранного хранилища")
    if (env.get("PEAKCLIP_STORAGE_SECRET_KEY") or "").strip() in {"", "peakclip-rehearsal-secret"}:
        problems.append("PEAKCLIP_STORAGE_SECRET_KEY: задайте секрет выбранного хранилища")
    return problems


if __name__ == "__main__":
    issues = secret_problems(os.environ)
    if issues:
        print("Стек не запущен: проверьте настройки .env.prod.", file=sys.stderr)
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        raise SystemExit(1)
    print("Проверка секретов публичного стека пройдена." if public_stack(os.environ)
          else "Локальная репетиция: проверка публичных секретов не нужна.")
