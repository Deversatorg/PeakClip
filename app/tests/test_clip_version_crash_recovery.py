"""Recovery for a worker interrupted between alias replacement and version commit."""
import json
import os
import sys
import tempfile
import threading
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# This test exercises the pure on-disk manifest module. Its output-budget
# exception is only referenced by version switching, which this test does not
# call; keep the focused test independent of the optional SQLAlchemy runtime.
budget = types.ModuleType("jobs.output_budget")
budget.OutputBudgetExceeded = type("OutputBudgetExceeded", (Exception,), {})
sys.modules["jobs.output_budget"] = budget

from jobs import clip_versions


class WorkerKilled(BaseException):
    """Model SIGKILL: bypass ordinary Exception rollback handlers."""


def test_interrupted_alias_update_restores_previous_active_version():
    with tempfile.TemporaryDirectory() as folder:
        base = "clip"
        main = clip_versions.main_names(base)
        for role, name in main.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(("old-" + role).encode())
        original = clip_versions.ensure(folder, base)
        before = {}
        for role, name in main.items():
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    before[role] = f.read()

        # A render registers its rollback point before it starts replacing aliases.
        clip_versions.begin_render_update(folder, base)
        duplicate_cleanup = threading.Thread(
            target=clip_versions.release_render_update, args=(folder, base))
        duplicate_cleanup.start()
        duplicate_cleanup.join()
        assert clip_versions.recover_render_update(folder, base) is False
        replacement = os.path.join(folder, "_replacement.mp4")
        with open(replacement, "wb") as f:
            f.write(b"new-vertical")
        os.replace(replacement, os.path.join(folder, main["vertical"]))
        try:
            raise WorkerKilled()
        except WorkerKilled:
            pass

        # A concurrent profile request may read the manifest during a live
        # edit. It must not mistake the held lock for a dead worker.
        live = clip_versions.load(folder, base)
        assert live["active"] == original["active"]
        with open(os.path.join(folder, main["vertical"]), "rb") as f:
            assert f.read() == b"new-vertical"

        # Closing the OS handle models the kernel releasing a SIGKILLed worker's
        # advisory lock; the durable journal remains for a later cleanup/edit.
        # Wrapper cleanup must not depend on another lookup of the render target.
        clip_versions.release_current_render_update()
        assert clip_versions.recover_render_update(folder, base) is True
        recovered = clip_versions.load(folder, base)
        assert recovered["active"] == original["active"]
        after = {}
        for role, name in main.items():
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    after[role] = f.read()
        assert after == before
        assert not os.path.exists(clip_versions._render_update_path(folder, base))


def test_local_manifest_before_publication_rolls_back_after_worker_death():
    with tempfile.TemporaryDirectory() as folder:
        base = "clip"
        main = clip_versions.main_names(base)
        with open(os.path.join(folder, main["vertical"]), "wb") as f:
            f.write(b"original")
        clip_versions.ensure(folder, base)
        clip_versions.begin_render_update(folder, base)
        replacement = os.path.join(folder, "_replacement.mp4")
        with open(replacement, "wb") as f:
            f.write(b"committed")
        os.replace(replacement, os.path.join(folder, main["vertical"]))
        entry, data = clip_versions.add(folder, base, "framing", ("vertical",), prune=False)
        assert data["active"] == entry["id"]
        assert os.path.exists(clip_versions._render_update_path(folder, base))
        assert clip_versions.recover_render_update(folder, base) is False
        clip_versions.release_render_update(folder, base)
        assert clip_versions.recover_render_update(folder, base) is True
        with open(os.path.join(folder, main["vertical"]), "rb") as f:
            assert f.read() == b"original"
        assert clip_versions.load(folder, base)["active"] == "v1"


def test_published_manifest_survives_leftover_journal():
    with tempfile.TemporaryDirectory() as folder:
        base = "clip"
        main = clip_versions.main_names(base)
        with open(os.path.join(folder, main["vertical"]), "wb") as f:
            f.write(b"original")
        clip_versions.ensure(folder, base)
        clip_versions.begin_render_update(folder, base)
        replacement = os.path.join(folder, "_replacement.mp4")
        with open(replacement, "wb") as f:
            f.write(b"published")
        os.replace(replacement, os.path.join(folder, main["vertical"]))
        entry, _ = clip_versions.add(folder, base, "framing", ("vertical",), prune=False)
        clip_versions.set_blob(folder, base, entry["id"], {"vertical": "stored-id"})
        clip_versions.release_render_update(folder, base)
        with mock.patch.object(clip_versions, "_published_in_run", return_value=True):
            assert clip_versions.recover_render_update(folder, base) is True
        assert clip_versions.load(folder, base)["active"] == entry["id"]
        with open(os.path.join(folder, main["vertical"]), "rb") as f:
            assert f.read() == b"published"


def test_interrupted_switch_keeps_both_existing_versions():
    with tempfile.TemporaryDirectory() as folder:
        base = "clip"
        main = clip_versions.main_names(base)
        alias = os.path.join(folder, main["vertical"])
        with open(alias, "wb") as f:
            f.write(b"original")
        clip_versions.ensure(folder, base)
        with open(alias, "wb") as f:
            f.write(b"rendered")
        clip_versions.add(folder, base, "framing", ("vertical",), prune=False)
        clip_versions.begin_render_update(folder, base)
        clip_versions.activate(folder, base, "v1")
        clip_versions.release_render_update(folder, base)

        assert clip_versions.recover_render_update(folder, base) is True
        recovered = clip_versions.load(folder, base)
        assert recovered["active"] == "v2"
        assert {entry["id"] for entry in recovered["versions"]} == {"v1", "v2"}
        with open(alias, "rb") as f:
            assert f.read() == b"rendered"


def test_storage_failure_rolls_back_manifest_and_preserves_original_error():
    with tempfile.TemporaryDirectory() as folder:
        base = "clip"
        main = clip_versions.main_names(base)
        with open(os.path.join(folder, main["vertical"]), "wb") as f:
            f.write(b"original")
        first = clip_versions.ensure(folder, base)
        replacement = os.path.join(folder, "_replacement.mp4")
        with open(replacement, "wb") as f:
            f.write(b"rendered")
        os.replace(replacement, os.path.join(folder, main["vertical"]))
        entry, committed = clip_versions.add(folder, base, "framing", ("vertical",), prune=False)
        error = RuntimeError("storage unavailable")

        def fail_upload():
            raise error

        try:
            clip_versions.upload_with_rollback(
                fail_upload, folder, base, entry["id"], first["active"])
        except RuntimeError as exc:
            assert exc is error
        else:
            raise AssertionError("storage exception was swallowed")
        restored = clip_versions.load(folder, base)
        assert restored["active"] == first["active"]
        with open(os.path.join(folder, main["vertical"]), "rb") as f:
            assert f.read() == b"original"


if __name__ == "__main__":
    test_interrupted_alias_update_restores_previous_active_version()
    test_local_manifest_before_publication_rolls_back_after_worker_death()
    test_published_manifest_survives_leftover_journal()
    test_interrupted_switch_keeps_both_existing_versions()
    test_storage_failure_rolls_back_manifest_and_preserves_original_error()
    print("clip version crash recovery passed")
