import { useEffect, useState } from "react";
import {
  Table,
  Thead,
  Tbody,
  Tr,
  Th,
  Td,
  Badge,
  Text,
  IconButton,
  useToast,
} from "@chakra-ui/react";
import { FiCheck, FiCopy, FiRefreshCw } from "react-icons/fi";
import { api } from "../../lib/api";
import type { UrlHistoryPage } from "../../lib/url-history";

interface UrlHistoryPanelProps {
  /**
   * Whether the panel is the visible tab. Polling only runs while visible so
   * a hidden tab never hammers /api/url-history.
   */
  active?: boolean;
}

const POLL_INTERVAL_MS = 5000;
const DEFAULT_PER_PAGE = 50;

/**
 * Paste-log table: every URL submitted through the API, newest-first.
 * Deliberately separate from the outcome history (HistoryPanel) — this
 * answers "what did I paste?" independent of results. Fetches
 * GET /api/url-history on mount and while the tab is visible.
 */
export function UrlHistoryPanel({ active = true }: UrlHistoryPanelProps) {
  const [data, setData] = useState<UrlHistoryPage | null>(null);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  // Row key of the most recently copied URL, so the copy icon can tick to a
  // check mark briefly without a per-row component.
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const toast = useToast();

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

  useEffect(() => {
    if (!active) return undefined;
    let cancelled = false;
    const load = () => {
      setLoading(true);
      void api
        .get<UrlHistoryPage>("/url-history", {
          params: { page, per_page: DEFAULT_PER_PAGE },
        })
        .then(({ data: payload }) => {
          if (!cancelled) setData(payload);
        })
        .catch((err) => {
          const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
            .response?.data?.detail ?? (err as Error).message;
          toast({ title: "Failed to load URL history", description: msg, status: "error" });
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    };
    load();
    const timer = window.setInterval(load, POLL_INTERVAL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
    // load/toast are recreated per render but only close over stable pieces.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, page]);

  const entries = data?.entries ?? [];
  const totalPages = Math.max(1, data?.pages ?? 1);
  const clampedPage = Math.min(page, totalPages);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: "var(--space-2)" }}>
        <IconButton
          aria-label="Refresh URL history"
          size="sm"
          variant="outline"
          icon={<FiRefreshCw />}
          isLoading={loading}
          onClick={() => {
            // Force a re-fetch even when nothing changed server-side.
            setData(null);
            setPage(1);
          }}
        />
      </div>

      {!entries.length && !loading && (
        <Text>No URLs submitted yet.</Text>
      )}

      {entries.length > 0 && (
        <Table variant="simple" size="sm">
          <Thead>
            <Tr>
              <Th>Time</Th>
              <Th>Album</Th>
              <Th>URL</Th>
              <Th>Job</Th>
            </Tr>
          </Thead>
          <Tbody>
            {entries.map((entry, index) => (
              <Tr key={`${entry.job_id}-${entry.ts}-${index}`}>
                <Td whiteSpace="nowrap">
                  {new Date(entry.ts).toLocaleString()}
                </Td>
                <Td>
                  <Badge colorScheme="gray">{entry.album_id || "(unknown)"}</Badge>
                </Td>
                <Td maxW="320px">
                  <div style={{ display: "flex", alignItems: "center", gap: "var(--space-1)" }}>
                    <a
                      href={entry.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      title={entry.url}
                      style={{
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                        minWidth: 0,
                      }}
                    >
                      {entry.url}
                    </a>
                    <IconButton
                      aria-label="Copy URL"
                      size="xs"
                      variant="ghost"
                      colorScheme="gray"
                      flexShrink={0}
                      icon={copiedKey === `${entry.job_id}-${entry.ts}-${index}` ? <FiCheck /> : <FiCopy />}
                      onClick={() => void copyUrl(entry.url, `${entry.job_id}-${entry.ts}-${index}`)}
                    />
                  </div>
                </Td>
                <Td maxW="120px" isTruncated title={entry.job_id}>
                  <Text fontFamily="mono" fontSize="xs">
                    {entry.job_id.slice(0, 8)}
                  </Text>
                </Td>
              </Tr>
            ))}
          </Tbody>
        </Table>
      )}

      {totalPages > 1 && (
        <div style={{ display: "flex", justifyContent: "flex-end", gap: "var(--space-2)" }}>
          <Text fontSize="sm" color="gray.500">
            Page {clampedPage} of {totalPages} ({data?.total ?? 0} total)
          </Text>
          <IconButton
            aria-label="Previous page"
            size="sm"
            variant="outline"
            isDisabled={clampedPage <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
          />
          <IconButton
            aria-label="Next page"
            size="sm"
            variant="outline"
            isDisabled={clampedPage >= totalPages}
            onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
          />
        </div>
      )}
    </div>
  );
}