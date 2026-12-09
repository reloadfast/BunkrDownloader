import { memo } from "react";
import { GlassProgress } from "../primitives/GlassProgress";
import { formatBytes, formatSpeed } from "../../lib/format";
import { useTaskRow } from "../../lib/store";

/**
 * Single file progress row. Memoised on the task id and subscribes
 * directly to its own slice so a sibling's update won't cause this row
 * to re-render.
 */
export const TaskRow = memo(function TaskRow({ taskId }: { taskId: number }) {
  const task = useTaskRow(taskId);
  if (!task || !task.visible) return null;

  const bytes =
    task.bytes_total != null && task.bytes_total > 0
      ? `${formatBytes(task.bytes_done ?? 0)} / ${formatBytes(task.bytes_total)}`
      : "—";

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(140px, 1fr) 2fr max-content max-content max-content",
        alignItems: "center",
        gap: "var(--space-4)",
        padding: "var(--space-2) 0",
      }}
    >
      <span
        style={{
          fontSize: 13,
          fontWeight: 500,
          color: "var(--ink)",
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        {task.label}
      </span>
      <GlassProgress value={task.completed} label={task.label} />
      <span
        className="tabular"
        style={{
          textAlign: "right",
          fontSize: 12,
          color: "var(--ink-muted)",
          whiteSpace: "nowrap",
        }}
      >
        {bytes}
      </span>
      <span
        className="tabular"
        style={{
          textAlign: "right",
          fontSize: 12,
          color: "var(--ink-muted)",
          whiteSpace: "nowrap",
        }}
      >
        {formatSpeed(task.speed_bps)}
      </span>
      <span
        className="tabular"
        style={{
          textAlign: "right",
          fontSize: 12,
          color: "var(--ink-muted)",
        }}
      >
        {Math.round(task.completed)}%
      </span>
    </div>
  );
});
