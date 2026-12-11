"""Unit tests for the download-history store (src/web/history.py).

Test method names are the documentation; pylint's docstring check is
silenced module-wide following the tests/conftest.py precedent.
"""

# pylint: disable=missing-function-docstring

from __future__ import annotations

from pathlib import Path

import pytest

from src.web.history import (
    DEFAULT_MAX_RECORDS,
    OUTCOME_COMPLETED,
    OUTCOME_FAILED,
    OUTCOME_PARTIAL,
    HistoryStore,
    _resolve_max_records,
    album_key,
    build_record,
    classify_reason,
)


class TestAlbumKey:
    """album_key() must extract the last path segment safely."""

    def test_extracts_last_segment(self) -> None:
        assert album_key("https://bunkr.cr/a/abc123") == "abc123"

    def test_strips_trailing_slash(self) -> None:
        assert album_key("https://bunkr.cr/a/abc123/") == "abc123"

    def test_ignores_query_string(self) -> None:
        assert album_key("https://bunkr.cr/a/abc123?foo=bar") == "abc123"

    def test_ignores_fragment(self) -> None:
        assert album_key("https://bunkr.cr/a/abc123#section") == "abc123"

    def test_handles_empty_string(self) -> None:
        assert album_key("") == ""

    def test_handles_none(self) -> None:
        assert album_key(None) == ""  # type: ignore[arg-type]

    def test_handles_whitespace_only(self) -> None:
        assert album_key("   ") == ""

    def test_degrades_to_raw_on_unparseable(self) -> None:
        # urlparse tolerates most input; only truly broken URLs fall through
        raw = "not-a-url-at-all"
        assert album_key(raw) == raw


class TestBuildRecord:
    """build_record() produces the expected dict shape."""

    def test_shape_and_fields(self) -> None:
        record = build_record(
            job_id="job123",
            url="https://bunkr.cr/a/abc",
            outcome=OUTCOME_COMPLETED,
            files_total=5,
            files_ok=5,
            files_not_ok=0,
        )
        assert record["job_id"] == "job123"
        assert record["url"] == "https://bunkr.cr/a/abc"
        assert record["album_id"] == "abc"
        assert record["outcome"] == OUTCOME_COMPLETED
        assert record["files_total"] == 5
        assert record["files_ok"] == 5
        assert record["files_not_ok"] == 0
        # No file reported a size -> the record carries None, not a fake 0.
        assert record["bytes_total"] is None
        assert record["error"] is None
        assert "ts" in record

    def test_bytes_total_passes_through(self) -> None:
        record = build_record(
            job_id="job123",
            url="https://bunkr.cr/a/abc",
            outcome=OUTCOME_COMPLETED,
            files_total=1,
            files_ok=1,
            files_not_ok=0,
            bytes_total=4096,
        )
        assert record["bytes_total"] == 4096

    def test_includes_error_when_provided(self) -> None:
        record = build_record(
            job_id="job456",
            url="https://bunkr.cr/a/xyz",
            outcome=OUTCOME_FAILED,
            files_total=3,
            files_ok=0,
            files_not_ok=3,
            error="connection timeout",
        )
        assert record["error"] == "connection timeout"


class TestHistoryStore:
    """HistoryStore append/load/trim/corrupt-tolerance."""

    def test_append_and_records(self, tmp_path: Path) -> None:
        store = HistoryStore(path=str(tmp_path / "history.jsonl"))
        record1 = build_record(
            job_id="j1", url="https://bunkr.cr/a/aaa", outcome=OUTCOME_COMPLETED,
            files_total=1, files_ok=1, files_not_ok=0,
        )
        record2 = build_record(
            job_id="j2", url="https://bunkr.cr/a/bbb", outcome=OUTCOME_FAILED,
            files_total=2, files_ok=0, files_not_ok=2,
        )
        store.append(record1)
        store.append(record2)

        records = store.records()
        assert len(records) == 2
        # newest-first
        assert records[0]["job_id"] == "j2"
        assert records[1]["job_id"] == "j1"

    def test_total_count(self, tmp_path: Path) -> None:
        store = HistoryStore(path=str(tmp_path / "h.jsonl"))
        for i in range(5):
            store.append(build_record(
                job_id=f"j{i}", url=f"https://bunkr.cr/a/{i}",
                outcome=OUTCOME_COMPLETED, files_total=1, files_ok=1, files_not_ok=0,
            ))
        assert store.total() == 5

    def test_latest_successful(self, tmp_path: Path) -> None:
        store = HistoryStore(path=str(tmp_path / "h.jsonl"))
        store.append(build_record(
            job_id="j1", url="https://bunkr.cr/a/album1", outcome=OUTCOME_FAILED,
            files_total=1, files_ok=0, files_not_ok=1,
        ))
        store.append(build_record(
            job_id="j2", url="https://bunkr.cr/a/album1", outcome=OUTCOME_COMPLETED,
            files_total=1, files_ok=1, files_not_ok=0,
        ))
        store.append(build_record(
            job_id="j3", url="https://bunkr.cr/a/album1", outcome=OUTCOME_PARTIAL,
            files_total=2, files_ok=1, files_not_ok=1,
        ))

        latest = store.latest_successful("album1")
        assert latest is not None
        assert latest["job_id"] == "j3"
        assert latest["outcome"] == OUTCOME_PARTIAL

    def test_latest_successful_returns_none_for_unknown(self, tmp_path: Path) -> None:
        store = HistoryStore(path=str(tmp_path / "h.jsonl"))
        assert store.latest_successful("nonexistent") is None

    def test_latest_successful_returns_none_for_empty_album(self, tmp_path: Path) -> None:
        store = HistoryStore(path=str(tmp_path / "h.jsonl"))
        assert store.latest_successful("") is None

    def test_trim_if_needed(self, tmp_path: Path) -> None:
        # max_records=3, append 5, should keep only the newest 3
        store = HistoryStore(path=str(tmp_path / "h.jsonl"), max_records=3)
        for i in range(5):
            store.append(build_record(
                job_id=f"j{i}", url=f"https://bunkr.cr/a/{i}",
                outcome=OUTCOME_COMPLETED, files_total=1, files_ok=1, files_not_ok=0,
            ))

        records = store.records()
        assert len(records) == 3
        # newest-first: j4, j3, j2
        assert records[0]["job_id"] == "j4"
        assert records[1]["job_id"] == "j3"
        assert records[2]["job_id"] == "j2"

    def test_corrupt_lines_tolerated(self, tmp_path: Path) -> None:
        path = tmp_path / "h.jsonl"
        path.write_text(
            '{"job_id": "j1", "outcome": "completed"}\n'
            'this is not json\n'
            '{"job_id": "j2", "outcome": "failed"}\n',
            encoding="utf-8",
        )
        store = HistoryStore(path=str(path))
        records = store.records()
        # The corrupt line is skipped; valid lines are loaded
        assert len(records) == 2
        assert records[0]["job_id"] == "j2"
        assert records[1]["job_id"] == "j1"

    def test_env_path_override(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        custom_path = tmp_path / "custom_history.jsonl"
        monkeypatch.setenv("HISTORY_PATH", str(custom_path))

        # Re-import to pick up the env change? No — HistoryStore resolves on each op
        store = HistoryStore()  # uses env-derived path
        store.append(build_record(
            job_id="j1", url="https://bunkr.cr/a/test", outcome=OUTCOME_COMPLETED,
            files_total=1, files_ok=1, files_not_ok=0,
        ))

        assert custom_path.exists()
        content = custom_path.read_text(encoding="utf-8")
        assert "j1" in content

    def test_max_records_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HISTORY_MAX_RECORDS", "10")
        # Can't easily test the clamping without a real file, but the resolver
        # should not raise on a valid env value
        assert _resolve_max_records() == 10

    def test_invalid_max_records_env_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HISTORY_MAX_RECORDS", "not-a-number")
        assert _resolve_max_records() == DEFAULT_MAX_RECORDS


class TestClassifyReason:
    """classify_reason() separates dead URLs from worth-retrying failures."""

    def test_404_is_permanent(self) -> None:
        assert classify_reason(
            "RuntimeError: Error downloading from https://x/f/abc: "
            "404 Client Error: Not Found for url: https://x/f/abc",
        ) == "permanent"

    def test_gone_is_permanent(self) -> None:
        assert classify_reason("410 Gone") == "permanent"

    def test_timeout_is_transient(self) -> None:
        assert classify_reason(
            "ReadTimeout: HTTPSConnectionPool(host='x'): Read timed out.",
        ) == "transient"

    def test_connection_reset_is_transient(self) -> None:
        assert classify_reason("Connection reset by peer") == "transient"

    def test_unrecognised_is_unknown(self) -> None:
        assert classify_reason("simulated fetch failure") == "unknown"

    def test_empty_is_unknown(self) -> None:
        assert classify_reason(None) == "unknown"

    def test_permanent_wins_over_transient_markers(self) -> None:
        assert classify_reason("404 Not Found after connection reset") == "permanent"

    def test_retry_exhaustion_event_is_transient(self) -> None:
        assert classify_reason("Exceeded retry attempts") == "transient"

    def test_captured_timeout_text_is_transient(self) -> None:
        assert classify_reason(
            "Failed to download x.mp4. Check the log file. "
            "Last error: ReadTimeout: Read timed out. (read timeout=10)",
        ) == "transient"

    def test_captured_503_text_is_transient(self) -> None:
        assert classify_reason(
            "Last error: HTTPError: 503 Server Error for url",
        ) == "transient"
