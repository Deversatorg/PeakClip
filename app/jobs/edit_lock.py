"""PostgreSQL lock shared by direct version edits and deletion.

An in-process mutex cannot coordinate API workers. A transaction advisory
lock survives nested sessions used by version upload, and releases on rollback
or connection loss. Use a distinct key space from the job admission lock.
"""
import uuid

from sqlalchemy import text

_NAMESPACE = 806049272


def try_user_edit_lock(db, user_id):
    """Return False if another edit of this account is currently writing."""
    key = uuid.UUID(str(user_id))
    # PostgreSQL's two-int advisory key is namespaced independently from the
    # one-bigint locks used elsewhere. The first 32 UUID bits are enough for this small
    # pilot; a hash collision would only delay an unrelated edit.
    signed_half = int.from_bytes(key.bytes[:4], "big", signed=True)
    return bool(db.scalar(text(
        "SELECT pg_try_advisory_xact_lock(:namespace, :owner)"),
        {"namespace": _NAMESPACE, "owner": signed_half}))
