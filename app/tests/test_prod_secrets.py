"""Public Compose must reject sample credentials before migration and exposure."""
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from prod_secrets import secret_problems  # noqa: E402
from settings import Settings  # noqa: E402


sample = {}
for raw in (APP / ".env.prod.example").read_text(encoding="utf-8").splitlines():
    if raw and not raw.lstrip().startswith("#") and "=" in raw:
        name, value = raw.split("=", 1)
        sample[name] = value

assert secret_problems(sample) == [], "localhost rehearsal should keep working"

public = dict(sample, PEAKCLIP_SITE_ADDRESS="clips.example.com",
              PEAKCLIP_BASE_URL="https://clips.example.com")
problems = secret_problems(public)
for name in ("POSTGRES_PASSWORD", "PEAKCLIP_METRICS_TOKEN",
             "PEAKCLIP_GRAFANA_PASSWORD", "PEAKCLIP_REDIS_PASSWORD",
             "PEAKCLIP_STORAGE_ENDPOINT",
             "PEAKCLIP_STORAGE_ACCESS_KEY", "PEAKCLIP_STORAGE_SECRET_KEY"):
    assert any(name in issue for issue in problems), (name, problems)
assert not any(sample["POSTGRES_PASSWORD"] in issue for issue in problems)

good = dict(public, POSTGRES_PASSWORD="A9_sp3cial_Database_token_2026",
            PEAKCLIP_METRICS_TOKEN="B8_separate_Metrics_token_2026",
            PEAKCLIP_GRAFANA_PASSWORD="C7_separate_Grafana_token_2026",
            PEAKCLIP_REDIS_PASSWORD="R8_separate_Redis_token_2026",
            PEAKCLIP_STORAGE_ENDPOINT="https://bucket.example.com",
            PEAKCLIP_STORAGE_ACCESS_KEY="account-specific-access-key",
            PEAKCLIP_STORAGE_SECRET_KEY="D6_separate_Storage_token_2026")
assert secret_problems(good) == [], secret_problems(good)

for name in ("POSTGRES_PASSWORD", "PEAKCLIP_METRICS_TOKEN", "PEAKCLIP_GRAFANA_PASSWORD",
             "PEAKCLIP_REDIS_PASSWORD"):
    bad = dict(good, **{name: sample[name]})
    assert any(name in issue for issue in secret_problems(bad))
    bad[name] = "a" * 30
    assert any(name in issue for issue in secret_problems(bad))
    bad[name] = "short"
    assert any(name in issue for issue in secret_problems(bad))

reused = dict(good, PEAKCLIP_GRAFANA_PASSWORD=good["POSTGRES_PASSWORD"])
assert any("PEAKCLIP_GRAFANA_PASSWORD" in issue and "другого" in issue
           for issue in secret_problems(reused))
reused = dict(good, PEAKCLIP_REDIS_PASSWORD=good["POSTGRES_PASSWORD"])
assert any("PEAKCLIP_REDIS_PASSWORD" in issue and "другого" in issue
           for issue in secret_problems(reused))
empty_redis = dict(good, PEAKCLIP_REDIS_PASSWORD="")
assert any("PEAKCLIP_REDIS_PASSWORD" in issue for issue in secret_problems(empty_redis))
url_unsafe_redis = dict(good, PEAKCLIP_REDIS_PASSWORD="R8_separate@Redis_token_2026")
assert any("PEAKCLIP_REDIS_PASSWORD" in issue for issue in secret_problems(url_unsafe_redis))

command = [sys.executable, str(APP / "prod_secrets.py")]
blocked = subprocess.run(command, env={**os.environ, **public}, capture_output=True,
                         text=True, encoding="utf-8", errors="replace")
assert blocked.returncode == 1
assert sample["POSTGRES_PASSWORD"] not in blocked.stdout + blocked.stderr
allowed = subprocess.run(command, env={**os.environ, **good}, capture_output=True,
                         text=True, encoding="utf-8", errors="replace")
assert allowed.returncode == 0, allowed.stderr

with patch.dict(os.environ, {**public, "PEAKCLIP_PROD_STACK": "true"}, clear=True):
    # API startup repeats the migration gate, even if an operator tries to
    # recreate only the API against an already-completed migration container.
    service = Settings(_env_file=None,
                       database_url="postgresql+psycopg://peakclip:x@postgres/peakclip")
    assert any("POSTGRES_PASSWORD" in issue for issue in service.service_problems())
    assert any("PEAKCLIP_REDIS_PASSWORD" in issue for issue in service.service_problems())

irc = dict(good, PEAKCLIP_TWITCH_IRC_LOGIN="fixture_bot", PEAKCLIP_TWITCH_IRC_TOKEN="oauth:fixture-token")
assert secret_problems(irc) == []
for changed in ({"PEAKCLIP_TWITCH_IRC_LOGIN": ""}, {"PEAKCLIP_TWITCH_IRC_TOKEN": "oauth:"},
                {"PEAKCLIP_TWITCH_IRC_TOKEN": "oauth:private\r\nVALUE"}):
    issues = secret_problems({**irc, **changed})
    assert issues and all("PEAKCLIP_TWITCH_IRC_" in issue for issue in issues)
    assert all("fixture-token" not in issue and "private" not in issue for issue in issues)
with patch.dict(os.environ, irc, clear=True):
    service = Settings(_env_file=None)
    assert service.twitch_irc_login == "fixture_bot"
    assert service.twitch_irc_token.get_secret_value() == "oauth:fixture-token"
    assert "fixture-token" not in repr(service)
    assert "fixture-token" not in service.model_dump_json()

print("public sample credentials rejected, optional Twitch credentials validated and redacted")
