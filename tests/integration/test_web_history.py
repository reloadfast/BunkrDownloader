"""Integration tests for the download-history API endpoints and recording."""

from __future__ import annotations

import time
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.web.app import app as fastapi_app
from src.web.history import history_store


def _drain(client: TestClient, job_id: str, min_events: int = 4, timeout: float = 2.0) -> list:
    """Poll /events until we've accumulated at least ``min_events``."""

    deadline = time.time() + timeout
    last: list[dict] = []
    while time.time() < deadline:
        resp = client.get(f"/api/downloads/{job_id}/events")
        payload = resp.json()
        last = payload["events"]
        if len(last) >= min_events:
            return payload["events"]
        time.sleep(0.05)
    return last


class TestHistoryRecording:
    """The web layer records one history entry per processed URL."""

    def test_successful_url_records_completed(self, tmp_path) -> None:
        """A URL that downloads fully produces an 'completed' record."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=1)
            task = manager.add_task(current_task=0)
            for pct in (25, 50, 75, 100):
                manager.update_task(task, completed=pct)
            manager.update_log(event="info", details=f"done {url}")

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/abc"]})
            job_id = resp.json()["job_id"]
            _drain(client, job_id, min_events=4)
            time.sleep(0.1)  # let the job task finish

            records = history_store.records(limit=10)
            assert len(records) >= 1
            record = records[0]
            assert record["outcome"] == "completed"
            assert record["album_id"] == "abc"
            assert record["files_ok"] >= 1

    def test_failed_url_records_failed(self, tmp_path) -> None:
        """An exception from validate_and_download produces a 'failed' record."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            raise RuntimeError("simulated fetch failure")

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/fail"]})
            job_id = resp.json()["job_id"]
            # Wait for the job to fail
            for _ in range(20):
                job_info = client.get(f"/api/downloads/{job_id}").json()
                if job_info["status"] in ("failed", "completed", "cancelled"):
                    break
                time.sleep(0.05)

            records = history_store.records(limit=10)
            assert len(records) >= 1
            record = records[0]
            assert record["outcome"] == "failed"
            assert record["album_id"] == "fail"
            # The raw exception message reaches the record (not a placeholder),
            # and an unrecognised message classifies as unknown.
            assert "simulated fetch failure" in (record["error"] or "")
            assert record["reason"] == "unknown"

    def test_partial_url_records_partial(self, tmp_path) -> None:
        """A URL where some tasks are hidden (not_ok > 0) produces 'partial'."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=2)
            task1 = manager.add_task(current_task=0)
            task2 = manager.add_task(current_task=1)
            # task1 succeeds (visible, 100%)
            manager.update_task(task1, completed=100)
            # task2 is hidden (failure/skip)
            manager.update_task(task2, completed=0, visible=False)
            manager.update_log(event="Download error", details="some file failed")

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/partial"]})
            job_id = resp.json()["job_id"]
            _drain(client, job_id, min_events=4)
            time.sleep(0.1)

            records = history_store.records(limit=10)
            assert len(records) >= 1
            record = records[0]
            assert record["outcome"] == "partial"
            assert record["files_not_ok"] >= 1
            # Partial records list the failure event names that occurred.
            assert "Download error" in (record["error"] or "")

    def test_skipped_because_exists_records_completed(self, tmp_path) -> None:
        """Re-running an album whose files all exist records 'completed'.

        Regression: skip-because-exists tasks are hidden by the pipeline and
        hidden tasks counted as ``not_ok``, so a retry of an already-complete
        album could never record 'completed' — it stayed 'partial' forever
        with reason 'unknown'.
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=2)
            task1 = manager.add_task(current_task=0)
            task2 = manager.add_task(current_task=1)
            # Exactly what MediaDownloader._skip_file_download does for an
            # existing file: "Skipped download" log + hidden 100% task.
            for task in (task1, task2):
                manager.update_log(event="Skipped download", details="already downloaded")
                manager.update_task(task, completed=100, visible=False)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/done"]})
            time.sleep(0.3)

            records = history_store.records(limit=10)
            assert len(records) >= 1
            record = records[0]
            assert record["outcome"] == "completed"
            assert record["files_ok"] == 2
            assert record["files_not_ok"] == 0
            # No error message -> no failure to classify -> no reason badge.
            assert record["reason"] is None

    def test_mixed_fresh_download_and_skip_records_completed(self, tmp_path) -> None:
        """Fresh downloads plus skip-because-exists files still record 'completed'."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=2)
            fresh = manager.add_task(current_task=0)
            existing = manager.add_task(current_task=1)
            # Fresh download: visible task reaching 100%.
            manager.update_task(fresh, completed=100)
            # Already-on-disk file: hidden skip task + log event.
            manager.update_log(event="Skipped download", details="already downloaded")
            manager.update_task(existing, completed=100, visible=False)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/mixed"]})
            time.sleep(0.3)

            records = history_store.records(limit=10)
            assert len(records) >= 1
            record = records[0]
            assert record["outcome"] == "completed"
            assert record["files_ok"] == 2
            assert record["files_not_ok"] == 0


    def test_record_carries_summed_bytes_scoped_per_url(self, tmp_path) -> None:
        """bytes_total sums the per-file sizes, scoped per URL in a batch.

        The size of one URL's files must never leak into the next URL's
        record — the same per-URL watermark rule the outcome counts follow.
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=2)
            task1 = manager.add_task(current_task=0)
            task2 = manager.add_task(current_task=1)
            if str(url).endswith("/sized"):
                manager.update_task(task1, completed=100, bytes_total=1500)
                manager.update_task(task2, completed=100, bytes_total=2500)
            else:
                # No size reported at all (e.g. every file skipped because
                # it already existed on disk): the record must carry None.
                manager.update_task(task1, completed=100)
                manager.update_task(task2, completed=100)

        urls = [
            "https://bunkr.test/a/sized",
            "https://bunkr.test/a/unsized",
        ]
        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            client.post("/api/downloads", json={"urls": urls})
            time.sleep(0.3)

            records = history_store.records(limit=10)
            by_album = {r["album_id"]: r for r in records}
            assert by_album["sized"]["bytes_total"] == 4000
            assert by_album["unsized"]["bytes_total"] is None
            # The endpoint serves the same field (records pass through raw).
            resp = client.get("/api/history?limit=10")
            assert resp.status_code == 200
            served = {r["album_id"]: r for r in resp.json()}
            assert served["sized"]["bytes_total"] == 4000


class TestHistoryAPI:
    """GET /api/history returns records newest-first."""

    def test_history_endpoint_returns_records(self, tmp_path) -> None:
        """The endpoint serves persisted records."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/one"]})
            time.sleep(0.2)

            resp = client.get("/api/history?limit=10")
            assert resp.status_code == 200
            data = resp.json()
            assert isinstance(data, list)
            # At least one record should exist
            assert len(data) >= 1
            assert "outcome" in data[0]
            assert "album_id" in data[0]

    def test_history_limit_param(self, tmp_path) -> None:
        """The limit param caps the response."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            # Create 3 jobs
            for i in range(3):
                client.post("/api/downloads", json={"urls": [f"https://bunkr.test/a/{i}"]})
                time.sleep(0.05)
            time.sleep(0.2)

            resp = client.get("/api/history?limit=2")
            assert resp.status_code == 200
            data = resp.json()
            assert len(data) <= 2


class TestHistoryHits:
    """POST /api/downloads returns history_hits for previously downloaded albums."""

    def test_history_hits_on_resubmit(self, tmp_path) -> None:
        """Re-requesting an album that completed before includes a hit."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            # First download
            client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/dup"]})
            time.sleep(0.2)

            # Second download of the same album should have a history hit
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/dup"]})
            data = resp.json()
            assert "history_hits" in data
            # The hit should reference the album we just downloaded
            assert "dup" in data["history_hits"]
            hit = data["history_hits"]["dup"]
            assert hit["outcome"] in ("completed", "partial")

    def test_no_history_hits_for_new_album(self, tmp_path) -> None:
        """A brand-new album has no history hits."""

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": ["https://bunkr.test/a/brandnew"]})
            data = resp.json()
            assert "history_hits" in data
            # Should be empty for a first-time album
            assert data["history_hits"] == {}

    def test_batch_survives_systemexit_url(self, tmp_path) -> None:
        """A URL that makes check_url_type sys.exit(1) must not kill the loop.

        SystemExit derives from BaseException, so an ``except Exception`` arm
        misses it; without a dedicated arm the whole event loop (and every
        queued URL) dies mid-batch.
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            if "badshape" in str(url):
                raise SystemExit(1)
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        urls = [
            "https://bunkr.test/a/one",
            "https://cdn9.bunkr.ru/badshape.jpg",
            "https://bunkr.test/a/three",
        ]
        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": urls})
            job_id = resp.json()["job_id"]

            status = ""
            for _ in range(40):
                status = client.get(f"/api/downloads/{job_id}").json()["status"]
                if status in ("failed", "completed", "cancelled"):
                    break
                time.sleep(0.05)
            assert status == "failed"

            records = history_store.records(limit=10)
            by_album = {r["album_id"]: r for r in records}
            assert by_album["one"]["outcome"] == "completed"
            assert by_album["three"]["outcome"] == "completed"
            assert by_album["badshape.jpg"]["outcome"] == "failed"
            assert by_album["badshape.jpg"]["reason"] == "permanent"

    def test_batch_history_scopes_counts_per_url(self, tmp_path) -> None:
        """Hidden tasks from one URL must not mark later URLs 'partial'.

        Regression: the outcome summary used to scan every task seen since the
        job started, so a single hidden task made ALL subsequent records of a
        batch 'partial' with a cumulative files_total (the 'wall of unknown
        partials' the user reported).
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            manager.add_overall_task("fake-album", num_tasks=2)
            task1 = manager.add_task(current_task=0)
            task2 = manager.add_task(current_task=1)
            if "bad" in str(url):
                manager.update_task(task1, completed=100)
                manager.update_task(task2, completed=0, visible=False)
                manager.update_log(event="Download failed", details="simulated")
            else:
                manager.update_task(task1, completed=100)
                manager.update_task(task2, completed=100)

        urls = [
            "https://bunkr.test/a/bad",
            "https://bunkr.test/a/good",
        ]
        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            client.post("/api/downloads", json={"urls": urls})
            time.sleep(0.3)

            records = history_store.records(limit=10)
            by_album = {r["album_id"]: r for r in records}
            assert by_album["bad"]["outcome"] == "partial"
            assert by_album["bad"]["files_not_ok"] == 1
            # The clean URL after it must NOT inherit the hidden task: its own
            # record is per-URL, so it completes with zero not_ok.
            assert by_album["good"]["outcome"] == "completed"
            assert by_album["good"]["files_not_ok"] == 0
            assert by_album["good"]["files_total"] == 2

    def test_batch_continues_past_mid_batch_failure(self, tmp_path) -> None:
        """A raising URL must not abandon the rest of the batch.

        The user's preference is that a batch always progresses to its last
        URL: one hard-failing URL in the middle still leaves the URLs after
        it attempted and recorded.
        """

        async def _fake_validate(bunkr_status, url, manager, args=None, transfer_context=None):  # pylint: disable=unused-argument
            if "bad" in str(url):
                raise RuntimeError("simulated mid-batch failure")
            manager.add_overall_task("album", num_tasks=1)
            task = manager.add_task(current_task=0)
            manager.update_task(task, completed=100)

        urls = [
            "https://bunkr.test/a/one",
            "https://bunkr.test/a/bad",
            "https://bunkr.test/a/three",
        ]
        with (
            patch("src.web.app.validate_and_download", side_effect=_fake_validate),
            patch("src.web.app.get_bunkr_status_cached", return_value={}),
            patch.dict("os.environ", {"HISTORY_PATH": str(tmp_path / "h.jsonl")}),
            TestClient(fastapi_app) as client,
        ):
            resp = client.post("/api/downloads", json={"urls": urls})
            job_id = resp.json()["job_id"]

            # Wait for the job to reach a terminal status.
            status = ""
            for _ in range(40):
                status = client.get(f"/api/downloads/{job_id}").json()["status"]
                if status in ("failed", "completed", "cancelled"):
                    break
                time.sleep(0.05)
            assert status == "failed", "job with a failed URL must end failed"

            records = history_store.records(limit=10)
            by_album = {r["album_id"]: r for r in records}
            # All three URLs were attempted: the two good ones completed and
            # the bad one failed — the batch did not stop at the failure.
            assert by_album["one"]["outcome"] == "completed"
            assert by_album["three"]["outcome"] == "completed"
            assert by_album["bad"]["outcome"] == "failed"
