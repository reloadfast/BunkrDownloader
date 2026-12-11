/**
 * Wire types for the download-history API (GET /api/history).
 *
 * Mirrors the record shape built server-side in ``src/web/history.py::build_record``.
 */

export type HistoryOutcome = "completed" | "partial" | "failed" | "cancelled";

/** permanent = the URL/file is gone (404/410); transient = worth retrying. */
export type HistoryReason = "permanent" | "transient" | "unknown";

export interface HistoryRecord {
  job_id: string;
  url: string;
  album_id: string;
  outcome: HistoryOutcome;
  files_total: number;
  files_ok: number;
  files_not_ok: number;
  /** Summed size (bytes) of the URL's files; null/absent when nothing reported one. */
  bytes_total?: number | null;
  error: string | null;
  reason: HistoryReason | null;
  ts: string;
}

/** Maps an outcome to the StatusPill colour vocabulary. */
export function outcomeToStatus(outcome: HistoryOutcome): "completed" | "failed" | "cancelled" | "partial" {
  switch (outcome) {
    case "completed": return "completed";
    case "failed":    return "failed";
    case "cancelled": return "cancelled";
    case "partial":   return "partial";
    default:          return "partial";
  }
}

/** Outcomes whose URLs are worth offering for a retry. */
export function isRetryable(outcome: HistoryOutcome): boolean {
  return outcome === "failed" || outcome === "partial";
}