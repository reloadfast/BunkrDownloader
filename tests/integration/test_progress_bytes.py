"""Integration tests for byte-level progress and speed in task envelopes.

The progress pipeline collapses bytes to a percentage deep inside the
downloaders; the web layer must re-expand it into ``bytes_done``,
``bytes_total`` and a smoothed ``speed_bps`` on every ``task_updated``
envelope so the frontend can show sizes and rates.
"""

# pylint: disable=missing-function-docstring,redefined-outer-name,too-few-public-methods

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from src.web import app as app_module
from src.web.history import history_store


class TestByteProgress:
    """Task envelopes must carry bytes_done/bytes_total/speed_bps."""

    def test_task_envelopes_carry_bytes_and_speed(self, tmp_path, monkeypatch) -> None:
        monkeypatch.setenv("HISTORY_PATH", str(tmp_path / "h.jsonl"))
        history_store._records = None  # pylint: disable=protected-access

        total = 1024 * 1024

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            for done in (0, total // 4, total // 2, total):
                manager.update_task(
                    task,
                    completed=(done / total) * 100,
                    bytes_done=done,
                    bytes_total=total,
                )
                time.sleep(0.02)
            manager.update_task(task, completed=100)

        with monkeypatch.context() as mp:
            mp.setattr(app_module, "validate_and_download", _fake_validate)
            # Skip the real status-page fetch (10s timeout on a cold network)
            # so the fake validate runs immediately.
            mp.setattr(app_module, "get_bunkr_status_cached", lambda *a, **k: {})
            with TestClient(app_module.app) as client:
                resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/one"]})
                job_id = resp.json()["job_id"]

                events: list[dict] = []
                for _ in range(60):
                    body = client.get(f"/api/downloads/{job_id}/events?since=0").json()
                    events = body["events"]
                    if any(
                        e.get("type") == "task_updated"
                        and (e["task"].get("speed_bps") or 0) > 0
                        for e in events
                    ):
                        break
                    time.sleep(0.05)

                updated = [
                    e["task"] for e in events if e.get("type") == "task_updated"
                ]
                assert updated, "expected task_updated envelopes"
                assert all(t["bytes_total"] == total for t in updated)
                done_values = [t["bytes_done"] for t in updated if t["bytes_done"] is not None]
                assert done_values, "expected byte counts on task updates"
                speeds = [t["speed_bps"] for t in updated if t.get("speed_bps")]
                assert speeds, "expected a non-zero smoothed speed"
                assert all(s > 0 for s in speeds)
