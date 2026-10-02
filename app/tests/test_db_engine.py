"""Database connections must not auto-prepare statements in the job worker."""
import os
import sys
from unittest.mock import patch

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

import db  # noqa: E402


with patch.object(db.settings, "database_url", "postgresql+psycopg://user:pass@localhost/test"), \
     patch.object(db, "create_engine") as create_engine:
    db.reset()
    db.engine()
    assert create_engine.call_args.kwargs["connect_args"]["prepare_threshold"] is None
    db.reset()

print("ok: psycopg connections do not auto-prepare statements")
