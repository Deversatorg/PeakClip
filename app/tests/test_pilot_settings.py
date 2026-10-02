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

print("pilot settings ok")
