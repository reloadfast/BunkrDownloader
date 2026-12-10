"""Integration tests for the URL paste-log API (GET /api/url-history).

Mirrors tests/integration/test_web_history.py's harness: the web app is
exercised through a FastAPI TestClient with the download pipeline stubbed
out, and the paste-log path is redirected into tmp_path via URL_HISTORY_PATH.
"""

from __future__ import annotations

import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.web.app import app as fastapi_app
from src.web.url_history import url_paste_store


class TestUrlHistoryRecording:
    """POST /api/downloads appends one paste-log record per submitted URL."""

    def test_submission_records_paste(self, tmp_path) -> None:
        """A submitted URL appears in the paste log with its job_id."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/abc"]})
            job_id = resp.json()["job_id"]

            entries = url_paste_store.records(limit=10)
            assert len(entries) == 1
            entry = entries[0]
            assert entry["job_id"] == job_id
            assert entry["url"] == "https://bunkr.test/a/abc"
            assert entry["album_id"] == "abc"
            assert "ts" in entry

    def test_batch_records_every_url(self, tmp_path) -> None:
        """A multi-URL submission logs one paste record per URL."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            urls = [f"https://bunkr.test/a/{i}" for i in range(3)]
            resp = client.post("/api/downloads", json={"urls": urls})
            job_id = resp.json()["job_id"]

            entries = url_paste_store.records(limit=10)
            assert len(entries) == 3
            assert {e["album_id"] for e in entries} == {"0", "1", "2"}
            assert {e["job_id"] for e in entries} == {job_id}

    def test_paste_store_failure_never_breaks_job(self, tmp_path) -> None:
        """A broken paste store must not fail the download request.

        Same rule as the outcome history: best-effort reference data.
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch("src.web.app.url_paste_store.append", side_effect=OSError("disk on fire")),
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/abc"]})
            assert resp.status_code == 200
            job_id = resp.json()["job_id"]

            # The job itself still runs and records its outcome.
            status = ""
            for _ in range(40):
                status = client.get(f"/api/downloads/{job_id}").json()["status"]
                if status in ("failed", "completed", "cancelled"):
                    break
                time.sleep(0.05)
            assert status == "completed"


class TestUrlHistoryAPI:
    """GET /api/url-history serves the paste log newest-first, paginated."""

    def _seed(self, urls: list[str]) -> None:
        """Fill the paste store directly (bypasses the HTTP layer)."""

        for url in urls:
            url_paste_store.append(
                {
                    "ts": "2026-01-01T00:00:00+00:00",
                    "url": url,
                    "album_id": url.rsplit("/", 1)[-1],
                    "job_id": "seed",
                },
            )

    def test_empty_log(self, tmp_path) -> None:
        """An untouched paste log serves an empty, well-formed page."""
        with (
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.get("/api/url-history")
            assert resp.status_code == 200
            data = resp.json()
            assert data["entries"] == []
            assert data["total"] == 0
            assert data["page"] == 1
            assert data["pages"] == 1

    def test_pagination(self, tmp_path) -> None:
        """Pages slice newest-first and report the true total."""
        urls = [f"https://bunkr.test/a/{i}" for i in range(5)]
        with (
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            self._seed(urls)

            resp = client.get("/api/url-history?page=1&per_page=2")
            assert resp.status_code == 200
            data = resp.json()
            assert data["total"] == 5
            assert data["pages"] == 3
            assert data["page"] == 1
            assert len(data["entries"]) == 2
            # newest-first
            assert data["entries"][0]["album_id"] == "4"

            resp = client.get("/api/url-history?page=3&per_page=2")
            data = resp.json()
            assert data["page"] == 3
            assert len(data["entries"]) == 1
            assert data["entries"][0]["album_id"] == "0"

    def test_per_page_clamped(self, tmp_path) -> None:
        """per_page above the 500 cap is rejected by FastAPI validation."""

        with (
            patch.dict("os.environ", {"URL_HISTORY_PATH": str(tmp_path / "u.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.get("/api/url-history?per_page=501")
            assert resp.status_code == 422
