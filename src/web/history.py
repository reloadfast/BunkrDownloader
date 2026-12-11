"""Persistent download-history store for the web layer.

Records one JSON object per processed URL so the dashboard can answer
"what happened to album X?" across restarts: the in-memory :class:`~src.web.app.JobStore`
evicts terminal jobs (reaper TTL), but this store keeps a bounded, append-only
trail on disk.

Design constraints honoured here:

* **Observation only** — records are derived from manager calls the download
  pipeline already makes (:meth:`WebLiveManager.add_task` /
  :meth:`WebLiveManager.update_task`). Nothing in ``src/downloaders`` or
  ``src/crawlers`` knows this module exists.
* **Never break a job** — callers wrap every append in try/except; a corrupt
  or unwritable history file degrades to a warning, not a failed download.
* **Single writer, lazy loader** — appends happen on the event-loop thread;
  the file is re-read when the resolved path changes so tests (and operators
  pointing ``HISTORY_PATH`` elsewhere) get isolation without restarting.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from src.config import SESSION_LOG

logger = logging.getLogger(__name__)

#: Outcome vocabulary for one processed URL.
OUTCOME_COMPLETED = "completed"
OUTCOME_PARTIAL = "partial"
OUTCOME_FAILED = "failed"
OUTCOME_CANCELLED = "cancelled"

#: Failure-reason vocabulary: whether a failed URL is worth retrying.
REASON_PERMANENT = "permanent"
REASON_TRANSIENT = "transient"
REASON_UNKNOWN = "unknown"

_PERMANENT_MARKERS = (
    "404", "410", "not found", "gone", "no longer exists", "invalid url format",
)
_TRANSIENT_MARKERS = (
    "timed out", "timeout", "connection", "reset", "refused",
    "temporary", "unavailable", "maintenance",
    # Failure-event vocabulary: retry exhaustion and CDN throttling are by
    # definition worth another attempt; the real exception text captured by
    # the downloader (ReadTimeout/503/429/...) lands here too.
    "retry", "retries", "503", "429", "rate limit",
    "eof", "broken pipe", "ssl", "certificate",
)


def classify_reason(error_text: str | None) -> str:
    """Classify a failure message as permanent / transient / unknown.

    Message-based on purpose: ``validate_and_download`` wraps transport
    errors in ``RuntimeError`` before they reach the web layer, so the
    exception type alone carries no signal. Markers are matched
    case-insensitively; permanent wins when both families appear (a 404
    behind a timeout note is still a 404).
    """

    if not error_text:
        return REASON_UNKNOWN
    lowered = error_text.lower()
    if any(marker in lowered for marker in _PERMANENT_MARKERS):
        return REASON_PERMANENT
    if any(marker in lowered for marker in _TRANSIENT_MARKERS):
        return REASON_TRANSIENT
    return REASON_UNKNOWN

#: Outcomes that mean "the files for this album exist on disk (all or most)".
SUCCESSFUL_OUTCOMES = frozenset({OUTCOME_COMPLETED, OUTCOME_PARTIAL})

DEFAULT_MAX_RECORDS = 5000
_MIN_MAX_RECORDS = 10
_MAX_MAX_RECORDS = 100_000


def _resolve_history_path() -> str:
    """Return the configured history file path.

    ``HISTORY_PATH`` wins; otherwise the history sits next to ``session.log``
    (``SESSION_LOG_PATH``), which deployments already mount persistently —
    e.g. ``/app/logs/history.jsonl`` in the container.
    """

    configured = os.getenv("HISTORY_PATH", "").strip()
    if configured:
        return configured
    directory = os.path.dirname(SESSION_LOG)
    return os.path.join(directory, "history.jsonl") if directory else "history.jsonl"


def _resolve_max_records() -> int:
    """Return the bounded record cap from ``HISTORY_MAX_RECORDS`` (clamped)."""

    raw = os.getenv("HISTORY_MAX_RECORDS", "").strip()
    if not raw:
        return DEFAULT_MAX_RECORDS
    try:
        value = int(raw)
    except ValueError:
        logger.warning("HISTORY_MAX_RECORDS=%r is not an integer; using default", raw)
        return DEFAULT_MAX_RECORDS
    return max(_MIN_MAX_RECORDS, min(_MAX_MAX_RECORDS, value))


def album_key(url: str) -> str:
    """Extract a stable album/file identifier from a Bunkr URL — safely.

    Mirrors what ``src.url_utils.get_album_id`` produces (the last path
    segment) without going through :func:`~src.url_utils.check_url_type`,
    which raises ``ValueError`` on unexpected shapes (it used to call
    ``sys.exit(1)``; exit codes must never run on user-supplied input in
    request threads). Query strings and fragments are
    ignored so the same album reached via different CDN hosts collapses to one
    key; unparseable input degrades to the raw string.
    """

    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    try:
        path = urlparse(cleaned).path.rstrip("/")
    except ValueError:
        return cleaned
    segment = path.rsplit("/", 1)[-1] if path else ""
    return segment or cleaned


def build_record(  # pylint: disable=too-many-arguments
    *,
    job_id: str,
    url: str,
    outcome: str,
    files_total: int,
    files_ok: int,
    files_not_ok: int,
    error: str | None = None,
    reason: str | None = None,
    bytes_total: int | None = None,
) -> dict[str, Any]:
    """Build one history record dict.

    Shape (one JSON object per line in ``history.jsonl``):

    ``job_id``/``url``/``album_id``/``outcome``/``files_total``/``files_ok``/
    ``files_not_ok``/``bytes_total``/``error``/``reason``/``ts``. ``files_ok``
    counts files in their desired state: downloaded this run or skipped because
    they already existed on disk; ``files_not_ok`` counts tasks the pipeline hid
    as failures (fetch failure, maintenance). ``bytes_total`` is the summed size
    (in bytes) of the files whose size the pipeline reported for this URL; it is
    ``None`` when no file reported one (nothing transferred, or every file was
    skipped because it already existed on disk). ``reason`` classifies failures
    as permanent/transient/unknown (see :func:`classify_reason`) and is
    ``None`` when ``error`` is; ``error`` carries the raw message.
    """

    return {
        "job_id": job_id,
        "url": url,
        "album_id": album_key(url),
        "outcome": outcome,
        "files_total": files_total,
        "files_ok": files_ok,
        "files_not_ok": files_not_ok,
        "bytes_total": bytes_total,
        "error": error,
        "reason": reason,
        "ts": datetime.now(timezone.utc).isoformat(),
    }


class HistoryStore:
    """Append-only JSONL store of per-URL download outcomes."""

    def __init__(self, path: str | None = None, max_records: int | None = None) -> None:
        """Initialise an empty store.

        ``path``/``max_records`` override the env-derived defaults; when left
        ``None`` both are resolved from the environment on every operation so
        tests can monkeypatch ``HISTORY_PATH`` against a module-level singleton.
        """

        self._path = path
        self._max_records = max_records
        self._records: list[dict[str, Any]] | None = None
        self._loaded_path: str | None = None
        self._lock = threading.Lock()

    # -- public API ---------------------------------------------------------------

    def append(self, record: dict[str, Any]) -> None:
        """Persist one record and keep it in the bounded in-memory mirror."""

        with self._lock:
            self._ensure_loaded()
            assert self._records is not None  # guaranteed by _ensure_loaded
            self._records.append(record)
            self._persist_append(record)
            self._trim_if_needed()

    def records(self, limit: int | None = None) -> list[dict[str, Any]]:
        """Return records newest-first, optionally capped to ``limit``."""

        with self._lock:
            self._ensure_loaded()
            assert self._records is not None
            ordered = list(reversed(self._records))
            if limit is not None and limit >= 0:
                return ordered[:limit]
            return ordered

    def total(self) -> int:
        """Return the number of records currently retained."""

        with self._lock:
            self._ensure_loaded()
            assert self._records is not None
            return len(self._records)

    def latest_successful(self, album: str) -> dict[str, Any] | None:
        """Return the newest ``completed``/``partial`` record for an album key."""

        if not album:
            return None
        with self._lock:
            self._ensure_loaded()
            assert self._records is not None
            for record in reversed(self._records):
                if record.get("album_id") == album and record.get("outcome") in SUCCESSFUL_OUTCOMES:
                    return record
            return None

    # -- internals ------------------------------------------------------------------

    def _resolve_path(self) -> str:
        return self._path if self._path is not None else _resolve_history_path()

    def _resolve_max(self) -> int:
        return self._max_records if self._max_records is not None else _resolve_max_records()

    def _ensure_loaded(self) -> None:
        """Load the file into memory when missing or when the path changed."""

        path = self._resolve_path()
        if self._records is not None and path == self._loaded_path:
            return
        records: list[dict[str, Any]] = []
        try:
            with open(path, encoding="utf-8") as handle:  # pylint: disable=unspecified-encoding
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        parsed = json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning("Skipping corrupt history line in %s", path)
                        continue
                    if isinstance(parsed, dict):
                        records.append(parsed)
        except FileNotFoundError:
            records = []
        except OSError:
            logger.warning("History file %s is not readable; starting empty", path, exc_info=True)
        self._records = records[-self._resolve_max() :]
        self._loaded_path = path

    def _persist_append(self, record: dict[str, Any]) -> None:
        """Append one JSON line to the file, creating parent directories."""

        path = self._resolve_path()
        try:
            parent = os.path.dirname(path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:  # pylint: disable=unspecified-encoding
                handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        except OSError:
            logger.warning("Could not write history file %s", path, exc_info=True)

    def _trim_if_needed(self) -> None:
        """Rewrite the file keeping only the newest ``max_records`` lines."""

        assert self._records is not None  # guaranteed by caller
        cap = self._resolve_max()
        if len(self._records) <= cap:
            return
        self._records = self._records[-cap:]
        path = self._resolve_path()
        try:
            tmp = f"{path}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as handle:  # pylint: disable=unspecified-encoding
                for record in self._records:
                    handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            os.replace(tmp, path)
        except OSError:
            logger.warning("Could not trim history file %s", path, exc_info=True)


#: Module-level store used by the web app; env-driven path keeps it flexible.
history_store = HistoryStore()
