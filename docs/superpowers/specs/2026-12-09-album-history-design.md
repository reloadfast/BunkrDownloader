# Album/URL status history feature — design

Date: 2026-12-09
Status: implemented

## Problem

The web dashboard shows live progress for the *current* job, but jobs are
evicted from the in-memory `JobStore` after `JOB_TTL_HOURS`. Users had no way
to answer:

- "Did that album I requested yesterday finish, partially fail, or fail?"
- "Why did it fail?"
- "Was this album already downloaded?"

## Constraint (hard)

UI/UX only — zero changes to the download pipeline (`src/downloaders/`,
`src/crawlers/`, `downloader.py`, `main.py`, `src/bunkr_utils.py`).

## Design

### Key insight

`WebLiveManager` (web layer) already observes every task lifecycle call the
download pipeline makes: `add_task()`, `update_task(completed, visible)`,
`update_log(event)`. Task-hidden (`visible=False`) marks failures/skips;
completed>=100 + visible marks success. Per-URL outcomes can be derived in
the web layer only, by observing manager calls — zero changes to download
logic.

### New module: `src/web/history.py`

- `album_key(url)`: safe last-path-segment extractor (no `sys.exit` like
  `url_utils.check_url_type`).
- `build_record(...)`: dict shape `{job_id, url, album_id, outcome,
  files_total, files_ok, files_not_ok, error, ts}`.
- `HistoryStore`: append-only JSONL store, thread-safe, lazy loader, trims to
  `HISTORY_MAX_RECORDS` (default 5000). Path = `HISTORY_PATH` env or next to
  `SESSION_LOG` (i.e. `/app/logs/history.jsonl` in container → persistent
  mount). Methods: `append`, `records(limit)` newest-first, `total()`,
  `latest_successful(album)`.
- Module singleton: `history_store = HistoryStore()`.
- Outcome constants: `completed / partial / failed / cancelled`.

### Web layer changes (`src/web/app.py`)

1. **WebLiveManager**: added `_failure_events` counter and
   `_failure_details` list, populated by `update_log()` when the event name
   is in `_FAILURE_LOG_EVENTS`. Added `reset_failure_observation()` and
   `task_outcome_summary()` methods (web-layer internal, no contract change
   to the CLI manager trio).

2. **`_process_urls_in_job()`**: new helper extracted from
   `_run_download_job()` to keep statement count under pylint's 50-statement
   threshold. Wraps each URL's `validate_and_download()` in try/except/else;
   records the outcome (completed/partial/failed/cancelled) via
   `_record_history_url()` after each URL.

3. **`_record_history_url()`**: builds a record from the manager's
   `task_outcome_summary()` and appends to `history_store`. Wrapped in
   try/except so history never breaks a job.

4. **`GET /api/history`**: returns records newest-first, capped by `limit`
   query param (1–10000, default 100).

5. **`POST /api/downloads` response**: `DownloadResponse` gains an additive
   `history_hits` field — a dict mapping album key → latest successful
   record, so the UI can warn "already downloaded".

### Frontend changes

- `lib/history.ts`: wire types (`HistoryRecord`, `HistoryOutcome`) +
  `outcomeToStatus()` mapper.
- `components/history/HistoryPanel.tsx`: table of records (timestamp, album
  key, outcome pill, files ok/total, error snippet, URL link). Fetches from
  `GET /api/history?limit=200` on mount.
- `App.tsx`: "History" tab alongside Download/Settings.
- `StatusPill`: added "partial" variant (warning colour).
- `DownloadForm`: on submit, if response has `history_hits`, toast warning
  "This album was already downloaded on <date>" (non-blocking).

### Tests

- `tests/unit/test_history_store.py`: album_key normalization, build_record
  shape, HistoryStore append/load/trim/corrupt-line tolerance, env overrides.
- `tests/integration/test_web_history.py`: fake validate_and_download
  raising → failed record; partial path (task hidden) → partial;
  GET /api/history ordering; history_hits on resubmit.

### Env knobs

- `HISTORY_PATH`: where the JSONL file lives (default: next to session.log).
- `HISTORY_MAX_RECORDS`: upper bound on retained records (clamped 10–100000,
  default 5000).

## Gotchas honoured

- `check_url_type`/`get_album_id` call `sys.exit(1)` on bad input — never
  used on user-supplied URLs in web request threads; `history.py` has its own
  `album_key()`.
- `JobStore` is in-memory + reaped; `history.jsonl` is the durable layer.
- pylint held at 10.00; the URL loop was extracted to
  `_process_urls_in_job()` to stay under the 50-statement threshold.
- `history.jsonl` added to `.gitignore` (can appear in repo root during dev
  when `HISTORY_PATH` is unset).