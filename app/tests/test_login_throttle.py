"""Login limits must survive success without locking out an unrelated IP."""
import os
import sys
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from fastapi import HTTPException, Request, Response  # noqa: E402
from api.routers import auth  # noqa: E402
from api.schemas_auth import LoginRequest  # noqa: E402


class _Db:
    def execute(self, _query):
        return self

    def scalar_one_or_none(self):
        return SimpleNamespace(id=UUID(int=1), password_hash="stored")

    def commit(self):
        pass


def _request(ip):
    return Request({"type": "http", "method": "POST", "path": "/api/auth/login",
                    "headers": [], "client": (ip, 12345), "scheme": "http",
                    "server": ("testserver", 80)})


def _login(ip, email, password):
    try:
        auth.login(LoginRequest(email=email, password=password), _request(ip),
                   Response(), db=_Db())
        return 200
    except HTTPException as exc:
        return exc.status_code


def _limits():
    hits = Counter()

    def hit(key, limit, window_seconds=60):
        hits[key] += 1
        return hits[key] <= limit

    def reset(key):
        hits.pop(key, None)

    def charge(key, limit, window_seconds=60):
        return hit(key, limit, window_seconds), "local"

    def refund(key, _backend):
        hits[key] -= 1

    return hit, reset, charge, refund


def test_success_does_not_reset_failed_ip_budget():
    hit, reset, charge, refund = _limits()
    with patch.object(auth.ratelimit, "hit", side_effect=hit), \
         patch.object(auth.ratelimit, "reset", side_effect=reset), \
         patch.object(auth.ratelimit, "charge", side_effect=charge), \
         patch.object(auth.ratelimit, "refund", side_effect=refund), \
         patch.object(auth.passwords, "verify_password",
                      side_effect=lambda _hash, supplied: supplied == "correct"), \
         patch.object(auth.passwords, "needs_rehash", return_value=False), \
         patch.object(auth.sessions, "create", return_value="token"), \
         patch.object(auth.sessions, "set_cookie"), \
         patch.object(auth, "_account", return_value={}):
        for n in range(4):
            assert _login("192.0.2.1", f"other{n}@example.com", "wrong") == 401
        assert _login("192.0.2.1", "owner@example.com", "correct") == 200
        assert _login("192.0.2.1", "other5@example.com", "wrong") == 401
        assert _login("192.0.2.1", "other6@example.com", "wrong") == 429


def test_other_addresses_cannot_exhaust_owner_email_budget():
    hit, reset, charge, refund = _limits()
    with patch.object(auth.ratelimit, "hit", side_effect=hit), \
         patch.object(auth.ratelimit, "reset", side_effect=reset), \
         patch.object(auth.ratelimit, "charge", side_effect=charge), \
         patch.object(auth.ratelimit, "refund", side_effect=refund), \
         patch.object(auth.passwords, "verify_password",
                      side_effect=lambda _hash, supplied: supplied == "correct"), \
         patch.object(auth.passwords, "needs_rehash", return_value=False), \
         patch.object(auth.sessions, "create", return_value="token"), \
         patch.object(auth.sessions, "set_cookie"), \
         patch.object(auth, "_account", return_value={}):
        for n in range(5):
            assert _login(f"192.0.2.{n + 1}", "owner@example.com", "wrong") == 401
        assert _login("192.0.2.99", "owner@example.com", "correct") == 200


def test_many_successful_accounts_share_one_ip():
    hit, reset, charge, refund = _limits()
    with patch.object(auth.ratelimit, "hit", side_effect=hit), \
         patch.object(auth.ratelimit, "reset", side_effect=reset), \
         patch.object(auth.ratelimit, "charge", side_effect=charge), \
         patch.object(auth.ratelimit, "refund", side_effect=refund), \
         patch.object(auth.passwords, "verify_password", return_value=True), \
         patch.object(auth.passwords, "needs_rehash", return_value=False), \
         patch.object(auth.sessions, "create", return_value="token"), \
         patch.object(auth.sessions, "set_cookie"), \
         patch.object(auth, "_account", return_value={}):
        for n in range(10):
            assert _login("192.0.2.1", f"person{n}@example.com", "correct") == 200


def test_forwarded_header_is_not_a_client_identity():
    request = _request("192.0.2.10")
    request.scope["headers"] = [(b"x-forwarded-for", b"203.0.113.99")]
    assert auth._client_ip(request) == "192.0.2.10"


def test_busy_rehash_still_issues_session():
    hit, _, charge, refund = _limits()
    with (
        patch.object(auth.ratelimit, "hit", side_effect=hit),
        patch.object(auth.ratelimit, "charge", side_effect=charge),
        patch.object(auth.ratelimit, "refund", side_effect=refund),
        patch.object(auth.passwords, "verify_password", return_value=True),
        patch.object(auth.passwords, "needs_rehash", return_value=True),
        patch.object(auth.passwords, "hash_password", side_effect=auth.passwords.PasswordWorkBusy) as rehash,
        patch.object(auth.sessions, "create", return_value="token") as create,
        patch.object(auth.sessions, "set_cookie") as set_cookie,
        patch.object(auth, "_account", return_value={}),
    ):
        assert _login("192.0.2.1", "owner@example.com", "correct") == 200
        rehash.assert_called_once_with("correct")
        create.assert_called_once()
        assert create.call_args.args[1].password_hash == "stored"
        assert set_cookie.call_args.args[1] == "token"


if __name__ == "__main__":
    test_success_does_not_reset_failed_ip_budget()
    test_other_addresses_cannot_exhaust_owner_email_budget()
    test_many_successful_accounts_share_one_ip()
    test_forwarded_header_is_not_a_client_identity()
    test_busy_rehash_still_issues_session()
