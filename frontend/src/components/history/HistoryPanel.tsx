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
  useToast,
} from "@chakra-ui/react";
import { api } from "../../lib/api";
import { type HistoryRecord, outcomeToStatus } from "../../lib/history";
import { StatusPill } from "../primitives/StatusPill";

interface HistoryPanelProps {
  /** Optional: when set, the panel highlights records for this album. */
  highlightAlbum?: string;
}

/**
 * Download-history table: timestamp, album key, outcome, files ok/total, error.
 * Fetches from GET /api/history on mount and when the highlight changes.
 */
export function HistoryPanel({ highlightAlbum }: HistoryPanelProps) {
  const [records, setRecords] = useState<HistoryRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const toast = useToast();

  useEffect(() => {
    setLoading(true);
    void api
      .get<HistoryRecord[]>("/history", { params: { limit: 200 } })
      .then(({ data }) => {
        setRecords(data ?? []);
      })
      .catch((err) => {
        const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
          .response?.data?.detail ?? (err as Error).message;
        toast({ title: "Failed to load history", description: msg, status: "error" });
      })
      .finally(() => setLoading(false));
    // toast is stable per Chakra's docs; run on mount and highlight change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightAlbum]);

  if (loading) {
    return <Text>Loading history…</Text>;
  }

  if (!records.length) {
    return <Text>No download history yet.</Text>;
  }

  return (
    <Table variant="simple" size="sm">
      <Thead>
        <Tr>
          <Th>Time</Th>
          <Th>Album</Th>
          <Th>Outcome</Th>
          <Th>Files</Th>
          <Th>Error</Th>
          <Th>URL</Th>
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
              <Td maxW="200px" isTruncated title={rec.error ?? undefined}>
                {rec.error ?? "—"}
              </Td>
              <Td maxW="150px" isTruncated title={rec.url}>
                <a href={rec.url} target="_blank" rel="noopener noreferrer">
                  {rec.album_id || rec.url}
                </a>
              </Td>
            </Tr>
          );
        })}
      </Tbody>
    </Table>
  );
}