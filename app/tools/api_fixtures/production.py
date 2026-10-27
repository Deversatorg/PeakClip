"""Production-only run-form contracts from production-v1.0 (e3a9fa2).

These scenarios execute against that exact backend in an isolated checkout.
They are deliberately separate from M scenarios because production adds pilot
gates and a compact account banner response.
"""

from .engine import scenario
from .jobs import BODY, forget_starts


@scenario("GET /api/health", "pilot_ready", 200, area="system", source="p",
          notes="Production health includes pilotPaused=false; model/tool availability reflects the capture image.")
def health_ready(w):
    from settings import settings

    with w.patched(settings, "pilot_paused", False):
        return w.guest.get("/api/health")


@scenario("GET /api/health", "pilot_paused", 200, area="system", source="p",
          notes="Pilot pause is visible in health before the form offers a launch.")
def health_paused(w):
    from settings import settings

    with w.patched(settings, "pilot_paused", True):
        return w.guest.get("/api/health")


@scenario("POST /api/jobs", "pilot_paused", 503, code="pilot_paused", area="jobs", source="p",
          notes="The same verified account and form body are refused while the pilot is paused.")
def start_paused(w):
    from settings import settings

    with w.patched(settings, "pilot_paused", True):
        return w.owner.client.post("/api/jobs", json=BODY)


@scenario("POST /api/jobs", "rate_limited", 429, area="jobs", source="p",
          code="Слишком часто. Подождите немного и повторите.",
          notes="The owner's jobs:minute counter is filled before launch; Retry-After comes from spend().")
def start_rate_limited(w):
    from auth import ratelimit
    from settings import settings

    forget_starts(w)
    key = f"jobs:minute:{w.owner.user_id}"
    for _ in range(settings.job_starts_per_minute):
        ratelimit.hit(key, settings.job_starts_per_minute, 60)
    return w.owner.client.post("/api/jobs", json=BODY)


@scenario("POST /api/jobs", "queue_full", 503, code="queue_full", area="jobs", source="p",
          notes="Queue capacity is set to zero for this request; Retry-After comes from the service.")
def start_queue_full(w):
    from settings import settings

    with w.patched(settings, "queue_max_waiting", 0):
        return w.owner.client.post("/api/jobs", json=BODY)


@scenario("POST /api/jobs", "disk_space_low", 503, code="disk_space_low", area="jobs", source="p",
          notes="Disk admission raises the real DiskCapacityError without changing host disk usage.")
def start_disk_low(w):
    from api.routers import public
    from disk_capacity import DiskCapacityError

    def low_disk():
        raise DiskCapacityError("test-output", 1, 0)

    with w.patched(public, "require_free_disk", low_disk):
        return w.owner.client.post("/api/jobs", json=BODY)


@scenario("POST /api/jobs", "storage_exhausted", 402, code="storage_exhausted", area="jobs", source="p",
          notes="Account storage admission raises OutputBudgetExceeded with deterministic byte counts.")
def start_storage_full(w):
    from api.routers import public
    from jobs.output_budget import OutputBudgetExceeded

    def no_room(_user_id):
        raise OutputBudgetExceeded(950, 100, 1000)

    with w.patched(public.output_budget, "require_admission", no_room):
        return w.owner.client.post("/api/jobs", json=BODY)


CLIP_BODY = {
    **BODY,
    "url": "https://www.twitch.tv/example/clip/TestClip",
    "top": 1,
    "candidate_count": 30,
    "mode": "clip",
    "refine": False,
}


@scenario("POST /api/jobs", "clip_schema_rejected", 422, area="jobs", source="p",
          notes="Production e3a9fa2 accepts only highlights/sequential in JobRequest.mode; "
                "Twitch Clip support from M must be retained when the backends merge.")
def start_clip_schema_rejected(w):
    return w.owner.client.post("/api/jobs", json=CLIP_BODY)


@scenario("GET /api/jobs/active", "queued", 200, area="jobs", source="p",
          notes="The main form receives the full active job descriptor with params and start time.")
def active_main(w):
    w.run((), status="queued")
    return w.owner.client.get("/api/jobs/active")


@scenario("GET /api/account/active-job", "queued", 200, area="jobs", source="p",
          notes="The account banner receives a compact active job shape, unlike /api/jobs/active.")
def active_banner(w):
    w.run((), status="queued")
    return w.owner.client.get("/api/account/active-job")
