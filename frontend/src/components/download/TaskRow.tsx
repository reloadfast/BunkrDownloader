import { memo, useState } from "react";
import { IconButton, Tooltip, useToast } from "@chakra-ui/react";
import { FiX } from "react-icons/fi";
import { GlassProgress } from "../primitives/GlassProgress";
import { formatBytes, formatSpeed } from "../../lib/format";
import { useJobId, useJobStatus, useTaskRow } from "../../lib/store";
import { api } from "../../lib/api";

/**
 * Single file progress row. Memoised on the task id and subscribes
 * directly to its own slice so a sibling's update won't cause this row
 * to re-render. While the job is running, a skip button lets the user
 * drop this one file: the pipeline stops it between chunks, keeps any
 * partial resumable and never queues it for the retry pass.
 */
export const TaskRow = memo(function TaskRow({ taskId }: { taskId: number }) {
  const task = useTaskRow(taskId);
  const jobId = useJobId();
  const jobStatus = useJobStatus();
  const toast = useToast();
  const [skipping, setSkipping] = useState(false);

  const jobActive = jobStatus === "pending" || jobStatus === "running";

  const handleSkip = async () => {
    if (!jobId || skipping) return;
    setSkipping(true);
    try {
      await api.post(`/downloads/${jobId}/tasks/${taskId}/skip`);
      // The server hides the row via a task_updated event; nothing else to do.
    } catch (err) {
      const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
        .response?.data?.detail ?? (err as Error).message;
      toast({ title: "Failed to skip", description: msg, status: "error" });
      setSkipping(false);
    }
  };

  if (!task || !task.visible) return null;

  const bytes =
    task.bytes_total != null && task.bytes_total > 0
      ? `${formatBytes(task.bytes_done ?? 0)} / ${formatBytes(task.bytes_total)}`
      : "—";

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "minmax(140px, 1fr) 2fr max-content max-content max-content max-content",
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
      {jobActive && (
        <Tooltip label="Skip this file" hasArrow placement="left">
          <IconButton
            aria-label={`Skip ${task.label}`}
            icon={<FiX />}
            size="sm"
            variant="ghost"
            colorScheme="red"
            isDisabled={skipping}
            onClick={() => void handleSkip()}
          />
        </Tooltip>
      )}
    </div>
  );
});