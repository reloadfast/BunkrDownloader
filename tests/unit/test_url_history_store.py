"""Unit tests for the URL paste-log store (src/web/url_history.py).

Test method names are the documentation; pylint's docstring check is
silenced module-wide following the tests/conftest.py precedent.
"""

# pylint: disable=missing-function-docstring

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.web.url_history import (
    DEFAULT_MAX_PASTE_RECORDS,
    UrlPasteStore,
    _resolve_paste_max,
    build_paste_record,
)


class TestBuildPasteRecord:
    """build_paste_record() produces the expected dict shape."""

    def test_shape_and_fields(self) -> None:
        record = build_paste_record(job_id="job123", url="https://bunkr.test/a/abc")
        assert record["job_id"] == "job123"
        assert record["url"] == "https://bunkr.test/a/abc"
        # album_id reuses the outcome-history key derivation so the two
        # logs cross-reference.
        assert record["album_id"] == "abc"
        assert "ts" in record

    def test_empty_url_degrades_to_empty_album_id(self) -> None:
        record = build_paste_record(job_id="j", url="")
        assert record["album_id"] == ""


class TestUrlPasteStore:
    """UrlPasteStore append/load/trim/page."""

    def test_append_and_records_newest_first(self, tmp_path: Path) -> None:
        store = UrlPasteStore(path=str(tmp_path / "url_history.jsonl"))
        store.append(build_paste_record(job_id="j1", url="https://bunkr.test/a/one"))
        store.append(build_paste_record(job_id="j2", url="https://bunkr.test/a/two"))

        records = store.records()
        assert len(records) == 2
        # newest-first
        assert records[0]["job_id"] == "j2"
        assert records[1]["job_id"] == "j1"

    def test_page_returns_slice_and_total(self, tmp_path: Path) -> None:
        store = UrlPasteStore(path=str(tmp_path / "url_history.jsonl"))
        for i in range(5):
            store.append(build_paste_record(job_id=f"j{i}", url=f"https://bunkr.test/a/{i}"))

        entries, total = store.page(page=1, per_page=2)
        assert total == 5
        # newest-first: j4, j3
        assert [e["job_id"] for e in entries] == ["j4", "j3"]

        entries, total = store.page(page=3, per_page=2)
        assert total == 5
        # last page holds the oldest record
        assert [e["job_id"] for e in entries] == ["j0"]

    def test_page_out_of_range_is_empty(self, tmp_path: Path) -> None:
        store = UrlPasteStore(path=str(tmp_path / "url_history.jsonl"))
        store.append(build_paste_record(job_id="j1", url="https://bunkr.test/a/one"))

        entries, total = store.page(page=99, per_page=10)
        assert entries == []
        assert total == 1

    def test_trims_to_cap(self, tmp_path: Path) -> None:
        store = UrlPasteStore(path=str(tmp_path / "url_history.jsonl"), max_records=3)
        for i in range(5):
            store.append(build_paste_record(job_id=f"j{i}", url=f"https://bunkr.test/a/{i}"))

        records = store.records()
        assert len(records) == 3
        assert records[0]["job_id"] == "j4"
        assert records[2]["job_id"] == "j2"

    def test_corrupt_lines_tolerated(self, tmp_path: Path) -> None:
        path = tmp_path / "url_history.jsonl"
        path.write_text(
            '{"job_id": "j1"}\n'
            'not json\n'
            '{"job_id": "j2"}\n',
            encoding="utf-8",
        )
        store = UrlPasteStore(path=str(path))
        records = store.records()
        assert len(records) == 2

    def test_env_path_override(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        custom_path = tmp_path / "custom_url_history.jsonl"
        monkeypatch.setenv("URL_HISTORY_PATH", str(custom_path))

        store = UrlPasteStore()  # uses env-derived path
        store.append(build_paste_record(job_id="j1", url="https://bunkr.test/a/test"))

        assert custom_path.exists()
        lines = custom_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["job_id"] == "j1"

    def test_max_records_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("URL_HISTORY_MAX_RECORDS", "10")
        assert _resolve_paste_max() == 10

    def test_invalid_max_records_env_falls_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("URL_HISTORY_MAX_RECORDS", "not-a-number")
        assert _resolve_paste_max() == DEFAULT_MAX_PASTE_RECORDS
