"""Persistent paste-log of URLs submitted through the web API.

Separate from :mod:`src.web.history` (which records download *outcomes*):
this store keeps a bounded trail of every URL the user submitted, so the
dashboard can offer a "what did I paste?" reference independent of results.

Design constraints honoured here (same as the history store):

* **Never break a job** — appends are best-effort; callers wrap every
  append in try/except and a corrupt or unwritable file degrades to a
  warning, not a failed request.
* **Single writer, lazy loader** — appends happen on the event-loop thread;
  the file is re-read when the resolved path changes so tests (and operators
  pointing ``URL_HISTORY_PATH`` elsewhere) get isolation without restarting.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from src.config import SESSION_LOG
from src.web.history import HistoryStore, album_key

#: Default cap on retained paste records — matches ``HISTORY_MAX_RECORDS``.
DEFAULT_MAX_PASTE_RECORDS = 5000
_MIN_MAX_RECORDS = 10
_MAX_MAX_RECORDS = 100_000


def _resolve_paste_path() -> str:
    """Return the configured paste-log file path.

    ``URL_HISTORY_PATH`` wins; otherwise the file sits next to
    ``session.log`` (``SESSION_LOG_PATH``), which deployments already mount
    persistently — e.g. ``/app/logs/url_history.jsonl`` in the container.
    """

    configured = os.getenv("URL_HISTORY_PATH", "").strip()
    if configured:
        return configured
    directory = os.path.dirname(SESSION_LOG)
    return os.path.join(directory, "url_history.jsonl") if directory else "url_history.jsonl"


def _resolve_paste_max() -> int:
    """Return the bounded record cap from ``URL_HISTORY_MAX_RECORDS`` (clamped)."""

    raw = os.getenv("URL_HISTORY_MAX_RECORDS", "").strip()
    if not raw:
        return DEFAULT_MAX_PASTE_RECORDS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_PASTE_RECORDS
    return max(_MIN_MAX_RECORDS, min(_MAX_MAX_RECORDS, value))


def build_paste_record(*, job_id: str, url: str) -> dict[str, Any]:
    """Build one paste-log record dict.

    Shape (one JSON object per line in ``url_history.jsonl``):
    ``ts``/``url``/``album_id``/``job_id``. ``album_id`` reuses the same
    key derivation as the outcome history so the two logs cross-reference.
    """

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "url": url,
        "album_id": album_key(url),
        "job_id": job_id,
    }


class UrlPasteStore(HistoryStore):
    """Bounded append-only JSONL store of *submitted* URLs (the paste log).

    Inherits the append/trim/corrupt-tolerance machinery from
    :class:`~src.web.history.HistoryStore`; only the path and cap resolution
    differ (``URL_HISTORY_PATH`` / ``URL_HISTORY_MAX_RECORDS``).
    """

    def _resolve_path(self) -> str:
        """Return the paste-log path (constructor override wins, then env)."""

        if self._path is not None:
            return self._path
        return _resolve_paste_path()

    def _resolve_max(self) -> int:
        """Return the paste-log cap (constructor override wins, then env)."""

        if self._max_records is not None:
            return self._max_records
        return _resolve_paste_max()

    def page(
        self, page: int = 1, per_page: int = 100
    ) -> tuple[list[dict[str, Any]], int]:
        """Return ``(entries, total)`` for one page of the paste log.

        ``page`` is 1-based; entries come back newest-first. Out-of-range
        pages yield an empty list (the total still lets clients clamp).
        """

        records = self.records()
        total = len(records)
        start = (page - 1) * per_page
        return records[start : start + per_page], total


#: Module-level store used by the web app; env-driven path keeps it flexible.
url_paste_store = UrlPasteStore()
