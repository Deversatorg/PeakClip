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
        storage_bucket="pilot-clips",
        storage_public_endpoint="https://storage.example",
        legal_terms_version="pilot-v1",
        legal_terms_url="https://peakclip.example/terms/v1",
        legal_privacy_url="https://peakclip.example/privacy/v1",
        candidate_cache_max_gib=8,
        output_max_gib=2,
        candidate_cache_max_age_days=14,
        history_retention_days=90,
        audit_retention_days=90,
        usage_retention_days=90,
        deleted_account_retention_days=90,
        min_free_disk_gib=10,
        music_trends=False,
    )
    defaults.update(changes)
    return Settings(_env_file=None, **defaults)


with patch.dict(os.environ, {}, clear=True):
    assert Settings(_env_file=None).service_problems() == []
    assert any("PEAKCLIP_DATABASE_URL" in issue for issue in
               Settings(_env_file=None, base_url="https://clips.example.com")
               .service_problems())
    assert service().invites_required is True
    assert service().service_problems() == []
    unpublished = service(legal_terms_version="", legal_terms_url="",
                          legal_privacy_url="")
    assert not unpublished.legal_published
    assert any("PEAKCLIP_LEGAL_TERMS_VERSION" in issue
               for issue in unpublished.service_problems())
    published = service()
    assert published.legal_published
    assert published.service_problems() == []
    assert any("PEAKCLIP_LEGAL_TERMS_URL" in issue for issue in
               service(legal_terms_version="pilot-1",
                       legal_terms_url="http://peakclip.example/terms",
                       legal_privacy_url="https://peakclip.example/privacy")
               .service_problems())
    assert any("MAIL_BACKEND=log" in issue for issue in
               service(mail_backend="log").service_problems())
    assert any("PEAKCLIP_STORAGE_BUCKET" in issue for issue in
               service(storage_bucket="").service_problems())
    for endpoint in ("", "http://storage.example", "https://storage.localhost",
                     "https://192.168.1.10", "https://10.0.0.5", "https://[fd00::1]",
                     "https://minio:9000", "https://storage.internal",
                     "https://storage.local", "https://[broken"):
        assert any("PEAKCLIP_STORAGE_PUBLIC_ENDPOINT" in issue for issue in
                   service(storage_public_endpoint=endpoint).service_problems())
    assert not any("PEAKCLIP_STORAGE_BUCKET" in issue or
                   "PEAKCLIP_STORAGE_PUBLIC_ENDPOINT" in issue for issue in
                   service(base_url="https://localhost", cors_origins=["https://localhost"],
                           storage_bucket="", storage_public_endpoint="").service_problems())
    assert any("HTTPS" in issue for issue in
               service(base_url="http://peakclip.example").service_problems())
    assert any("DEV_UNLIMITED" in issue for issue in
               service(dev_unlimited=True).service_problems())
    assert any("CANDIDATE_CACHE_MAX_GIB" in issue for issue in
               service(candidate_cache_max_gib=0).service_problems())
    assert any("OUTPUT_MAX_GIB" in issue for issue in
               service(output_max_gib=0).service_problems())
    assert any("CANDIDATE_CACHE_MAX_AGE_DAYS" in issue for issue in
               service(candidate_cache_max_age_days=0).service_problems())
    assert any("HISTORY_RETENTION_DAYS" in issue for issue in
               service(history_retention_days=0).service_problems())
    assert any("AUDIT_RETENTION_DAYS" in issue for issue in
               service(audit_retention_days=0).service_problems())
    assert any("USAGE_RETENTION_DAYS" in issue for issue in
               service(usage_retention_days=0).service_problems())
    assert any("DELETED_ACCOUNT_RETENTION_DAYS" in issue for issue in
               service(deleted_account_retention_days=0).service_problems())
    assert any("MIN_FREE_DISK_GIB" in issue for issue in
               service(min_free_disk_gib=0).service_problems())
    for option, name in (
        ("invites_required", "INVITES_REQUIRED"),
        ("lab", "PEAKCLIP_LAB"),
        ("music_trends", "PEAKCLIP_MUSIC_TRENDS"),
        ("music_burn", "PEAKCLIP_MUSIC_BURN"),
        ("music_full", "PEAKCLIP_MUSIC_FULL"),
        ("footage_presets", "PEAKCLIP_FOOTAGE_PRESETS"),
        ("footage_links", "PEAKCLIP_FOOTAGE_LINKS"),
    ):
        unsafe_value = False if option == "invites_required" else True
        assert any(name in issue for issue in
                   service(**{option: unsafe_value}).service_problems())
        assert not any(name in issue for issue in
                       service(base_url="https://localhost",
                               cors_origins=["https://localhost"],
                               **{option: unsafe_value}).service_problems())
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
    assert any("PEAKCLIP_SMTP_SECURITY" in issue for issue in
               service(smtp_security="none").service_problems())
    assert any("PEAKCLIP_SMTP_SECURITY" in issue for issue in
               service(mail_backend="resend", resend_api_key="test-key",
                       smtp_security="none").service_problems())
    assert service(smtp_security="ssl").service_problems() == []
    assert not any("PEAKCLIP_SMTP_SECURITY" in issue for issue in
                   service(base_url="https://localhost",
                           cors_origins=["https://localhost"],
                           smtp_security="none").service_problems())
    assert any("PEAKCLIP_SMTP_PASSWORD" in issue for issue in
               service(smtp_username="operator").service_problems())
    assert any("PEAKCLIP_RESEND_API_KEY" in issue for issue in
               service(mail_backend="resend").service_problems())
    assert service(mail_backend="resend", resend_api_key="test-key").service_problems() == []
    assert service(site_address="clips.example.com",
                   base_url="https://clips.example.com",
                   cors_origins=["https://clips.example.com"]).service_problems() == []
    # Mail verification/reset and OAuth callbacks must use the exact public
    # origin served by Caddy. Matching only the hostname accepts a dead port
    # or a path prefix and silently sends unusable links to invitees.
    for bad_base in ("https://clips.example.com:8443",
                     "https://clips.example.com/subpath",
                     "https://clips.example.com?campaign=pilot"):
        assert any("PEAKCLIP_BASE_URL" in issue for issue in
                   service(site_address="clips.example.com",
                           base_url=bad_base,
                           cors_origins=["https://clips.example.com"])
                   .service_problems())
    assert (service(site_address="clips.example.com:8443",
                    base_url="https://clips.example.com:8443",
                    cors_origins=["https://clips.example.com:8443"])
            .service_problems() == [])
    assert (service(site_address="clips.example.com:443",
                    base_url="https://clips.example.com",
                    cors_origins=["https://clips.example.com"])
            .service_problems() == [])

print("pilot settings ok")
