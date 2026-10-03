"""Безопасные настройки закрытого пилота без запущенной базы и Redis."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from settings import Settings


def service(**changes):
    defaults = dict(
        database_url="postgresql+psycopg://user:pass@localhost/peakclip",
        cors_origins=["https://peakclip.example"],
        base_url="https://peakclip.example",
        mail_backend="smtp",
        smtp_host="smtp.example",
    )
    defaults.update(changes)
    return Settings(_env_file=None, **defaults)


with patch.dict(os.environ, {}, clear=True):
    assert service().invites_required is True
    assert service().service_problems() == []
    assert any("MAIL_BACKEND=log" in issue for issue in
               service(mail_backend="log").service_problems())
    assert any("HTTPS" in issue for issue in
               service(base_url="http://peakclip.example").service_problems())
    assert any("DEV_UNLIMITED" in issue for issue in
               service(dev_unlimited=True).service_problems())
    assert not any("MAIL_BACKEND=log" in issue for issue in
                   service(base_url="https://localhost", mail_backend="log").service_problems())
    public_site = service(site_address="clips.example.com",
                          base_url="https://localhost",
                          cors_origins=["https://localhost"], mail_backend="log")
    issues = public_site.service_problems()
    assert any("PEAKCLIP_SITE_ADDRESS" in issue for issue in issues)
    assert any("MAIL_BACKEND=log" in issue for issue in issues)
    assert any("PEAKCLIP_CORS_ORIGINS" in issue for issue in issues)
    assert any("PEAKCLIP_CORS_ORIGINS" in issue for issue in
               service(cors_origins=["https://localhost"]).service_problems())
    assert any("PEAKCLIP_BASE_URL" in issue for issue in
               service(base_url="").service_problems())
    assert any("PEAKCLIP_SMTP_HOST" in issue for issue in
               service(smtp_host="").service_problems())
    assert any("PEAKCLIP_SMTP_PASSWORD" in issue for issue in
               service(smtp_username="operator").service_problems())
    assert any("PEAKCLIP_RESEND_API_KEY" in issue for issue in
               service(mail_backend="resend").service_problems())
    assert service(mail_backend="resend", resend_api_key="test-key").service_problems() == []
    assert service(site_address="clips.example.com",
                   base_url="https://clips.example.com",
                   cors_origins=["https://clips.example.com"]).service_problems() == []

print("pilot settings ok")
