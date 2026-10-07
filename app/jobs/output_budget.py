"""Account output budget for stored media and deletion work still in flight."""

from sqlalchemy import func, select

from models import Clip, DeletionTask
from settings import settings


class OutputBudgetExceeded(Exception):
    """A complete clip or version would exceed the account's output budget."""

    def __init__(self, used, incoming, limit):
        super().__init__("Лимит хранения готовых клипов исчерпан. "
                         "Удалите старые нарезки или дождитесь их очистки.")
        self.used = used
        self.incoming = incoming
        self.limit = limit


def limit_bytes():
    return int(settings.output_max_gib * 1024 ** 3)


def charged_bytes(db, user_id):
    """Include objects being deleted until their durable cleanup succeeds."""
    recorded = db.scalar(select(func.coalesce(func.sum(Clip.bytes), 0)).where(
        Clip.user_id == user_id)) or 0
    pending = sum(int((payload or {}).get("bytes") or 0) for payload in db.scalars(
        select(DeletionTask.payload).where(DeletionTask.user_id == user_id)))
    return int(recorded) + pending


def require_room(db, user_id, incoming):
    """Call while holding the User row lock through commit of the upload."""
    limit = limit_bytes()
    if not limit:
        return
    used = charged_bytes(db, user_id)
    if used + incoming > limit:
        raise OutputBudgetExceeded(used, incoming, limit)


def require_admission(user_id):
    """Cheap early refusal; the locked upload preflight remains authoritative."""
    if not limit_bytes():
        return
    from db import session_factory
    with session_factory()() as db:
        require_room(db, user_id, 1)
