"""Одноразово: поставить в очередь копию прошлого прогона с теми же параметрами."""
import sys
import uuid

sys.path.insert(0, "/app")
sys.path.insert(0, "/app/src")
from db import session_factory  # noqa: E402
from models import Job  # noqa: E402
from jobs import queue  # noqa: E402

src_id = sys.argv[1]
with session_factory()() as db:
    ref = db.get(Job, uuid.UUID(src_id))
    params = dict(ref.params)
    params["unmetered"] = True
    job = Job(user_id=ref.user_id, status="queued", platform=ref.platform,
              source_url=ref.source_url, vod_id=ref.vod_id, params=params)
    db.add(job)
    db.commit()
    job_id = str(job.id)
print(job_id, queue.enqueue(job_id))
