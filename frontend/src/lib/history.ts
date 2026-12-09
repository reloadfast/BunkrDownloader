/**
 * Wire types for the download-history API (GET /api/history).
 *
 * Mirrors the record shape built server-side in ``src/web/history.py::build_record``.
 */

export type HistoryOutcome = "completed" | "partial" | "failed" | "cancelled";

export interface HistoryRecord {
  job_id: string;
  url: string;
  album_id: string;
  outcome: HistoryOutcome;
  files_total: number;
  files_ok: number;
  files_not_ok: number;
  error: string | null;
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