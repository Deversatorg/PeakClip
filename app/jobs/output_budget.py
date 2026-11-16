"""Account output budget for stored media and deletion work still in flight."""

from sqlalchemy import func, select

from models import Clip, DeletionTask, Job, UploadIntent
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
    """Count recorded, pending-delete and reserved uploads against the limit."""
    # Failed runs retain Clip rows until expiry cleanup, but their media is
    # hidden from the owner and cannot be deleted through the clip UI.
    recorded = db.scalar(select(func.coalesce(func.sum(Clip.bytes), 0))
                         .select_from(Clip).join(Job, Job.id == Clip.job_id)
                         .where(Clip.user_id == user_id, Job.status != "error")) or 0
    pending = sum(int((payload or {}).get("bytes") or 0) for payload in db.scalars(
        select(DeletionTask.payload).where(DeletionTask.user_id == user_id)))
    planned = db.scalar(select(func.coalesce(func.sum(UploadIntent.bytes), 0)).where(
        UploadIntent.user_id == user_id)) or 0
    return int(recorded) + pending + int(planned)


def require_room(db, user_id, incoming):
    """Call under the User lock before durable reservation or Clip commit."""
    limit = limit_bytes()
    if not limit:
        return
    used = charged_bytes(db, user_id)
    if used + incoming > limit:
        raise OutputBudgetExceeded(used, incoming, limit)


def require_admission(user_id, db=None):
    """Cheap early refusal; the locked upload preflight remains authoritative."""
    if not limit_bytes():
        return
    if db is not None:
        require_room(db, user_id, 1)
    else:
        from db import session_factory
        with session_factory()() as session:
            require_room(session, user_id, 1)
