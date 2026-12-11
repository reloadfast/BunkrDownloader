import { useEffect, useState } from "react";
import {
  Table,
  Thead,
  Tbody,
  Tr,
  Th,
  Td,
  Badge,
  Button,
  Text,
  IconButton,
  useToast,
} from "@chakra-ui/react";
import { FiCheck, FiCopy, FiRefreshCw } from "react-icons/fi";
import { api } from "../../lib/api";
import { formatBytes } from "../../lib/format";
import {
  type HistoryRecord,
  isRetryable,
  outcomeToStatus,
} from "../../lib/history";
import { useJobStore } from "../../lib/store";
import { StatusPill } from "../primitives/StatusPill";

interface HistoryPanelProps {
  /** Optional: when set, the panel highlights records for this album. */
  highlightAlbum?: string;
  /**
   * Whether the panel is the visible tab. Polling only runs while visible so
   * a hidden History tab never hammers /api/history.
   */
  active?: boolean;
}

const POLL_INTERVAL_MS = 5000;

const REASON_COLOR: Record<string, string> = {
  permanent: "red",
  transient: "orange",
  unknown: "gray",
};

/**
 * Download-history table: timestamp, album key, outcome, files ok/total,
 * total size, failure reason, error, retry action. Fetches GET /api/history
 * on mount.
 *
 * Retry re-submits the record's URL through the normal POST /api/downloads
 * path, so a retried batch behaves exactly like a fresh paste: per-URL
 * isolation, history recording, and progress tracking all apply.
 */
export function HistoryPanel({ highlightAlbum, active = true }: HistoryPanelProps) {
  const [records, setRecords] = useState<HistoryRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [retrying, setRetrying] = useState(false);
  // Row key of the most recently copied URL, so the copy icon can tick to a
  // check mark briefly without a per-row component.
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const toast = useToast();

  const refresh = () => {
    setLoading(true);
    void api
      .get<HistoryRecord[]>("/history", { params: { limit: 100 } })
      .then(({ data }) => {
        setRecords(data ?? []);
      })
      .catch((err) => {
        const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
          .response?.data?.detail ?? (err as Error).message;
        toast({ title: "Failed to load history", description: msg, status: "error" });
      })
      .finally(() => setLoading(false));
  };

  useEffect(refresh, [highlightAlbum]);

  // Auto-refresh while the History tab is the visible one: new records land
  // server-side as each URL finishes, so the table fills in on its own.
  useEffect(() => {
    if (!active) return undefined;
    refresh();
    const timer = setInterval(refresh, POLL_INTERVAL_MS);
    return () => clearInterval(timer);
    // refresh is recreated per render but only closes over stable pieces.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  const retryUrls = async (urls: string[]) => {
    const unique = Array.from(new Set(urls));
    if (!unique.length) return;
    setRetrying(true);
    try {
      const { data } = await api.post("/downloads", { urls: unique });
      useJobStore.getState().setJob(data.job_id, "pending");
      toast({
        title: `Retrying ${unique.length} URL${unique.length === 1 ? "" : "s"}`,
        description: `Tracking job ${data.job_id}`,
        status: "info",
      });
    } catch (err) {
      const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
        .response?.data?.detail ?? (err as Error).message;
      toast({ title: "Retry failed to start", description: msg, status: "error" });
    } finally {
      setRetrying(false);
    }
  };

  const copyUrl = async (url: string, key: string) => {
    try {
      await navigator.clipboard.writeText(url);
    } catch {
      toast({ title: "Copy failed", description: "Clipboard unavailable", status: "error" });
      return;
    }
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1500);
  };

  if (loading && !records.length) {
    return <Text>Loading history…</Text>;
  }

  if (!records.length) {
    return <Text>No download history yet.</Text>;
  }

  const retryable = records.filter((r) => isRetryable(r.outcome));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
      {retryable.length > 0 && (
        <div style={{ display: "flex", justifyContent: "flex-end", gap: "var(--space-2)" }}>
          <IconButton
            aria-label="Refresh history"
            size="sm"
            variant="outline"
            icon={<FiRefreshCw />}
            onClick={refresh}
          />
          <Button
            size="sm"
            colorScheme="orange"
            isLoading={retrying}
            onClick={() => void retryUrls(retryable.map((r) => r.url))}
          >
            Retry all failed/partial ({retryable.length})
          </Button>
        </div>
      )}
      {retryable.length === 0 && (
        <div style={{ display: "flex", justifyContent: "flex-end" }}>
          <IconButton
            aria-label="Refresh history"
            size="sm"
            variant="outline"
            icon={<FiRefreshCw />}
            onClick={refresh}
          />
        </div>
      )}
      <Table variant="simple" size="sm">
        <Thead>
          <Tr>
            <Th>Time</Th>
            <Th>Album</Th>
            <Th>Outcome</Th>
            <Th>Files</Th>
            <Th>Size</Th>
            <Th>Why</Th>
            <Th>Error</Th>
            <Th>URL</Th>
            <Th aria-label="Retry" />
          </Tr>
        </Thead>
        <Tbody>
          {records.map((rec) => {
            const isHighlighted = highlightAlbum && rec.album_id === highlightAlbum;
            return (
              <Tr key={`${rec.job_id}-${rec.ts}`} bg={isHighlighted ? "blue.50" : undefined}>
                <Td whiteSpace="nowrap">
                  {new Date(rec.ts).toLocaleString()}
                </Td>
                <Td>
                  <Badge colorScheme={isHighlighted ? "blue" : "gray"}>
                    {rec.album_id || "(unknown)"}
                  </Badge>
                </Td>
                <Td>
                  <StatusPill status={outcomeToStatus(rec.outcome)} />
                </Td>
                <Td whiteSpace="nowrap">
                  {rec.files_ok}/{rec.files_total}
                  {rec.files_not_ok > 0 && (
                    <Text as="span" color="red.500" ml={2}>
                      ({rec.files_not_ok} failed)
                    </Text>
                  )}
                </Td>
                <Td whiteSpace="nowrap" title={rec.bytes_total != null ? `${rec.bytes_total} bytes` : undefined}>
                  {formatBytes(rec.bytes_total)}
                </Td>
                <Td>
                  {rec.reason ? (
                    <Badge colorScheme={REASON_COLOR[rec.reason] ?? "gray"}>
                      {rec.reason}
                    </Badge>
                  ) : (
                    <Text as="span" color="gray.500">—</Text>
                  )}
                </Td>
                <Td maxW="240px" isTruncated title={rec.error ?? undefined}>
                  {rec.error ?? "—"}
                </Td>
                <Td maxW="240px">
                  <div style={{ display: "flex", alignItems: "center", gap: "var(--space-1)" }}>
                    <a
                      href={rec.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={rec.url}
                      style={{
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        minWidth: 0,
                      }}
                    >
                      {rec.url}
                    </a>
                    <IconButton
                      aria-label="Copy URL"
                      size="xs"
                      variant="ghost"
                      colorScheme="gray"
                      flexShrink={0}
                      icon={copiedKey === `${rec.job_id}-${rec.ts}` ? <FiCheck /> : <FiCopy />}
                      onClick={() => void copyUrl(rec.url, `${rec.job_id}-${rec.ts}`)}
                    />
                  </div>
                </Td>
                <Td>
                  {isRetryable(rec.outcome) && (
                    <IconButton
                      aria-label={`Retry ${rec.album_id || rec.url}`}
                      size="xs"
                      icon={<FiRefreshCw />}
                      isLoading={retrying}
                      onClick={() => void retryUrls([rec.url])}
                    />
                  )}
                </Td>
              </Tr>
            );
          })}
        </Tbody>
      </Table>
    </div>
  );
}