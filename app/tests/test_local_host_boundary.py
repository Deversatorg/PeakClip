"""The no-account tool accepts requests only for its explicit local hosts."""
import sys
from pathlib import Path
from unittest.mock import patch

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))
sys.path.insert(0, str(APP_DIR / "src"))

import local_mode  # noqa: E402
local_mode.enable()

from fastapi.testclient import TestClient  # noqa: E402
import app as webapp  # noqa: E402
from settings import Settings, settings  # noqa: E402


def test_local_bind_requires_explicit_network_opt_in():
    assert Settings(database_url="").bind_host == "127.0.0.1"
    assert Settings(database_url="", listen_host="0.0.0.0").bind_host == "0.0.0.0"
    assert Settings(database_url="postgresql://example/db").bind_host == "0.0.0.0"


def test_rebound_host_rejected_before_origin_check():
    with patch.object(settings, "local_allowed_hosts", ""), TestClient(webapp.app) as client:
        assert client.get("/api/live", headers={"Host": "localhost:8420"}).status_code == 200
        assert client.get("/api/live", headers={"Host": "127.0.0.1:8420"}).status_code == 200
        assert client.get("/api/live", headers={"Host": "[::1]:8420"}).status_code == 200
        assert client.get("/api/live", headers={"Host": "rebound.example"}).status_code == 403
        assert client.post("/api/nonexistent", headers={
            "Host": "rebound.example", "Origin": "http://rebound.example"}).status_code == 403
        with patch.object(settings, "local_allowed_hosts", "trusted.example"):
            assert client.get("/api/live", headers={"Host": "trusted.example"}).status_code == 200
        # The account-backed service still accepts its public host.
        with patch.object(settings, "database_url", "postgresql://example/db"):
            assert client.get("/api/live", headers={"Host": "public.example"}).status_code == 200


def test_dev_compose_ports_are_loopback_only():
    compose = (APP_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    assert '"127.0.0.1:8420:8420"' in compose
    assert '"127.0.0.1:11434:11434"' in compose
    assert '"8420:8420"' not in compose
    assert '"11434:11434"' not in compose


def test_ml_profiles_bind_inside_container():
    compose = (APP_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    ml = compose.split("\n  peakclip-ml:\n", 1)[1].split("\n  peakclip-semantic:\n", 1)[0]
    semantic = compose.split("\n  peakclip-semantic:\n", 1)[1].split("\n  postgres:\n", 1)[0]
    assert "PEAKCLIP_LISTEN_HOST=0.0.0.0" in ml
    assert "extends: peakclip-ml" in semantic


if __name__ == "__main__":
    test_local_bind_requires_explicit_network_opt_in()
    test_rebound_host_rejected_before_origin_check()
    test_dev_compose_ports_are_loopback_only()
    test_ml_profiles_bind_inside_container()
