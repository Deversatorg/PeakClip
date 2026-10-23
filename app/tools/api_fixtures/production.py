"""Production-only run-form contracts from production-v1.0 (e3a9fa2).

These scenarios execute against that exact backend in an isolated checkout.
They are deliberately separate from M scenarios because production adds pilot
gates and a compact account banner response.
"""

from .engine import scenario
from .jobs import BODY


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
