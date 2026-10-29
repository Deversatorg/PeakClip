"""CPU-only durable publisher. Run alongside the GPU RQ worker."""
import os
import sys
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
for path in (BASE_DIR, os.path.join(BASE_DIR, "src")):
    if path not in sys.path:
        sys.path.insert(0, path)


def _serve(slot):
    from jobs.publication import run_once
    from obs import journal
    while True:
        try:
            if not run_once():
                time.sleep(1)
        except KeyboardInterrupt:
            return
        except Exception as exc:
            journal.exception("publication_worker_failed", exc, slot=slot)
            time.sleep(5)


def main():
    from obs import journal
    journal.configure("publisher")
    # Two claims let a slow PUT for one account coexist with another user's
    # publication. PostgreSQL leases fence duplicate work across both slots.
    threads = [threading.Thread(target=_serve, args=(slot,),
                                name=f"publication-{slot}") for slot in (1, 2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
