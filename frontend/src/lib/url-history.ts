/**
 * Wire types for the URL paste-log API (GET /api/url-history).
 *
 * Mirrors the record shape built server-side in
 * ``src/web/url_history.py::build_paste_record``. This is the *paste log*
 * (what the user submitted), deliberately separate from the download
 * *outcome* history in ``./history`` (what happened to each URL).
 */

export interface UrlPasteRecord {
  ts: string;
  url: string;
  album_id: string;
  job_id: string;
}

export interface UrlHistoryPage {
  entries: UrlPasteRecord[];
  total: number;
  page: number;
  per_page: number;
  pages: number;
}
