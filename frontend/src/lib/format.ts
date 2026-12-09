/**
 * Human-readable byte formatting shared by the progress components.
 * Binary units (1024) to match what transfer manifests and HEAD
 * content-lengths report.
 */

const UNITS = ["B", "KB", "MB", "GB", "TB"] as const;

/** Format a byte count as e.g. "12.3 MB"; null/undefined -> "—". */
export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined || !Number.isFinite(n) || n < 0) return "—";
  if (n < 1024) return `${n} B`;
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${UNITS[unit]}`;
}

/** Format a bytes/second rate as e.g. "2.1 MB/s"; null/<=0 -> "—". */
export function formatSpeed(bps: number | null | undefined): string {
  if (bps === null || bps === undefined || !Number.isFinite(bps) || bps <= 0) {
    return "—";
  }
  return `${formatBytes(bps)}/s`;
}