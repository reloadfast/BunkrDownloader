import {
  Button,
  FormControl,
  FormLabel,
  IconButton,
  Input,
  SimpleGrid,
  Switch,
  Textarea,
  Tooltip,
  useDisclosure,
  useToast,
} from "@chakra-ui/react";
import { FiFolder, FiRefreshCw } from "react-icons/fi";
import { useEffect, useState } from "react";
import { Surface } from "../primitives/Surface";
import { DirectoryPickerDialog } from "./DirectoryPickerDialog";
import { api } from "../../lib/api";
import { parseList, parseUrls, optionalTrimmed } from "../../lib/util";
import { usePersistentState } from "../../hooks/usePersistentState";
import { useJobStore } from "../../lib/store";
import type { HistoryRecord } from "../../lib/history";

interface Settings {
  logLevel: "debug" | "info" | "warning" | "error";
  maxWorkers: number;
  statusPage: string;
  apiEndpoint: string;
  downloadReferer: string;
  fallbackDomain: string;
  userAgent: string;
  segments: number;
  segmentMinSizeMb: number;
  maxConnections: number;
  partialMaxAgeHours: number;
  linkRefreshMax: number;
  manifestResetMax: number;
}

interface FormState {
  urls: string;
  include: string;
  ignore: string;
  customPath: string;
  disableDiskCheck: boolean;
}

const EMPTY_FORM: FormState = {
  urls: "",
  include: "",
  ignore: "",
  customPath: "",
  disableDiskCheck: false,
};

/** Cap on tracked pending URLs so localStorage can't grow without bound. */
const PENDING_URL_CAP = 5000;

/** How often to check the history store for completed submissions. */
const PENDING_POLL_MS = 5000;

/** Pending entries older than this stop being tracked, so an abandoned
 *  job (server restart, permanently-failed URLs) can't keep the poller —
 *  and the localStorage mirror — alive forever. */
const PENDING_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

/** One submitted URL awaiting its outcome. ``job_id``+``url`` is the exact
 *  key used to match history records, so re-submits never cross-talk. */
interface PendingEntry {
  job_id: string;
  url: string;
  /** Submit time (ISO); kept for debugging, not used for matching. */
  ts: string;
}

const pendingKey = (jobId: string, url: string): string => `${jobId}\u0000${url}`;

/** Remove textarea lines whose trimmed value is in ``done``. */
function dropLines(value: string, done: Set<string>): string {
  const lines = value.split(/\r?\n/);
  const kept = lines.filter((line) => !done.has(line.trim()));
  return kept.length === lines.length ? value : kept.join("\n");
}

interface DownloadFormProps {
  settings: Settings;
  onJobStarted: (jobId: string) => void;
}

/**
 * URLs / include / ignore / custom-path input card + submit button.
 * Persists form state to ``localStorage`` between reloads.
 */
export function DownloadForm({ settings, onJobStarted }: DownloadFormProps) {
  const [form, setForm] = usePersistentState<FormState>("bunkrdownloader:form", EMPTY_FORM);
  // Submitted URLs awaiting their outcome. A textarea line is removed only
  // when the history store records ``completed`` for that exact URL — failed,
  // partial and cancelled URLs stay put so they can be retried or re-pasted.
  const [pending, setPending] = usePersistentState<PendingEntry[]>(
    "bunkrdownloader:pending-urls",
    [],
  );
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [directories, setDirectories] = useState({ path: "", entries: [] as string[] });
  const [loadingDirs, setLoadingDirs] = useState(false);
  const picker = useDisclosure();
  const toast = useToast();

  const loadDirs = async (basePath?: string, silent = false) => {
    setLoadingDirs(true);
    try {
      const { data } = await api.get("/directories", {
        params: basePath ? { basePath } : undefined,
      });
      setDirectories({ path: data.path, entries: data.directories ?? [] });
      return data.path as string;
    } catch (err) {
      const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
        .response?.data?.detail ?? (err as Error).message;
      if (!silent) {
        toast({ title: "Failed to load directories", description: msg, status: "error" });
      }
      return null;
    } finally {
      setLoadingDirs(false);
    }
  };

  useEffect(() => {
    // Silent on mount: the preview listing is a convenience for the picker.
    // A failure here shouldn't toast on every page load — the user will see
    // the real error if they explicitly click Pick or Refresh.
    void loadDirs(undefined, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Drain pending URLs: poll the history store and drop each submitted line
  // from the textarea only once its own record says ``completed``. Failed,
  // partial and cancelled URLs stay put so they can be retried. Runs only
  // while something is pending, so an idle form costs nothing.
  useEffect(() => {
    if (!pending.length) return undefined;
    let cancelled = false;
    const drain = async () => {
      if (cancelled) return;
      // Prune entries that are too old to ever resolve (abandoned jobs).
      // If that empties the list the effect deactivates via its dependency.
      const cutoff = Date.now() - PENDING_MAX_AGE_MS;
      const fresh = pending.filter((p) => Date.parse(p.ts) >= cutoff);
      if (fresh.length !== pending.length) setPending(fresh);
      if (!fresh.length) return;
      try {
        const { data } = await api.get<HistoryRecord[]>("/history", {
          // Window must cover everything we're waiting for, plus whatever
          // landed since the last poll; the endpoint caps limit at 10000.
          params: { limit: Math.min(10_000, Math.max(1_000, pending.length * 2)) },
        });
        if (cancelled) return;
        const records = data ?? [];
        // Match on job_id+url so a re-submitted URL is only dropped when
        // *this* job's record completes, not an earlier job's.
        const doneKeys = new Set(
          records
            .filter((r) => r.outcome === "completed")
            .map((r) => pendingKey(r.job_id, r.url)),
        );
        const doneUrls = new Set<string>();
        for (const p of pending) {
          if (doneKeys.has(pendingKey(p.job_id, p.url))) doneUrls.add(p.url);
        }
        if (!doneUrls.size) return;
        // Functional updates: the user may have submitted more URLs (or
        // edited the textarea) while this fetch was in flight.
        setPending((prev) => prev.filter((p) => !doneKeys.has(pendingKey(p.job_id, p.url))));
        setForm((prev) => ({ ...prev, urls: dropLines(prev.urls, doneUrls) }));
      } catch {
        // History polling is best-effort; retry on the next tick.
      }
    };
    void drain();
    const timer = window.setInterval(drain, PENDING_POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending]);

  const openPicker = async () => {
    const resolved = await loadDirs(form.customPath || undefined, !!form.customPath);
    if (resolved !== null) picker.onOpen();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const urls = parseUrls(form.urls);
    if (!urls.length) {
      toast({ title: "Add at least one URL", status: "warning" });
      return;
    }
    setIsSubmitting(true);
    useJobStore.getState().reset();
    try {
      const network = {
        status_page: optionalTrimmed(settings.statusPage),
        api_endpoint: optionalTrimmed(settings.apiEndpoint),
        download_referer: optionalTrimmed(settings.downloadReferer),
        user_agent: optionalTrimmed(settings.userAgent),
        fallback_domain: optionalTrimmed(settings.fallbackDomain),
      };
      const payload = {
        urls,
        include: parseList(form.include),
        ignore: parseList(form.ignore),
        custom_path: form.customPath || null,
        disable_disk_check: form.disableDiskCheck,
        log_level: settings.logLevel,
        max_workers: settings.maxWorkers,
        segments: settings.segments,
        segment_min_size_mb: settings.segmentMinSizeMb,
        max_connections: settings.maxConnections,
        partial_max_age_hours: settings.partialMaxAgeHours,
        link_refresh_max: settings.linkRefreshMax,
        manifest_reset_max: settings.manifestResetMax,
        network,
      };
      const { data } = await api.post("/downloads", payload);
      onJobStarted(data.job_id);
      // Track the submitted URLs as pending: each line leaves the textarea
      // only when the history store records ``completed`` for it (see the
      // drain effect above). Failed/partial/cancelled URLs stay for retry.
      const submittedAt = new Date().toISOString();
      setPending((prev) => {
        const known = new Set(prev.map((p) => pendingKey(p.job_id, p.url)));
        const additions = urls
          .filter((u) => !known.has(pendingKey(data.job_id, u)))
          .map((u) => ({ job_id: data.job_id as string, url: u, ts: submittedAt }));
        const next = [...prev, ...additions];
        // Bound the list: keep the newest entries if it somehow overflows.
        return next.length > PENDING_URL_CAP ? next.slice(-PENDING_URL_CAP) : next;
      });
      // Non-blocking warning if any requested album was already downloaded.
      const hits = data.history_hits ?? {};
      const hitKeys = Object.keys(hits);
      if (hitKeys.length > 0) {
        const first = hits[hitKeys[0]];
        toast({
          title: "Previously downloaded",
          description:
            hitKeys.length === 1
              ? `Album ${hitKeys[0]} was already downloaded on ${new Date(first.ts).toLocaleDateString()}`
              : `${hitKeys.length} albums in this request were already downloaded`,
          status: "warning",
          duration: 6000,
          isClosable: true,
        });
      }
      toast({
        title: "Download started",
        description: `Tracking job ${data.job_id}`,
        status: "success",
      });
    } catch (err) {
      const msg = (err as { response?: { data?: { detail?: string } }; message?: string })
        .response?.data?.detail ?? (err as Error).message;
      toast({ title: "Failed to start download", description: msg, status: "error" });
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <>
      <Surface variant="cardLg" as="section">
        <form onSubmit={handleSubmit}>
          <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-5)" }}>
            <FormControl isRequired>
              <FormLabel>Bunkr URLs</FormLabel>
              <Tooltip label="Paste one album or file URL per line" hasArrow placement="top-start">
                <Textarea
                  value={form.urls}
                  onChange={(e) => setForm((p) => ({ ...p, urls: e.target.value }))}
                  placeholder="One URL per line"
                  minH="140px"
                  fontFamily="mono"
                  resize="vertical"
                />
              </Tooltip>
            </FormControl>

            <SimpleGrid columns={{ base: 1, lg: 2 }} spacing={4}>
              <FormControl>
                <FormLabel>Include filters</FormLabel>
                <Textarea
                  value={form.include}
                  onChange={(e) => setForm((p) => ({ ...p, include: e.target.value }))}
                  placeholder="Keywords to include"
                  minH="90px"
                  resize="vertical"
                />
              </FormControl>
              <FormControl>
                <FormLabel>Ignore filters</FormLabel>
                <Textarea
                  value={form.ignore}
                  onChange={(e) => setForm((p) => ({ ...p, ignore: e.target.value }))}
                  placeholder="Keywords to skip"
                  minH="90px"
                  resize="vertical"
                />
              </FormControl>
            </SimpleGrid>

            <FormControl>
              <FormLabel>Custom download directory</FormLabel>
              <div style={{ display: "flex", gap: "var(--space-2)", alignItems: "center" }}>
                <Input
                  value={form.customPath}
                  onChange={(e) => setForm((p) => ({ ...p, customPath: e.target.value }))}
                  placeholder="Defaults to ./Downloads"
                  flex={1}
                />
                <Tooltip label="Pick a directory" hasArrow>
                  <Button leftIcon={<FiFolder />} onClick={openPicker}>
                    Pick
                  </Button>
                </Tooltip>
                <Tooltip label="Refresh the directory list" hasArrow>
                  <IconButton
                    aria-label="Refresh directories"
                    icon={<FiRefreshCw />}
                    onClick={() => void loadDirs(form.customPath || directories.path || undefined)}
                    isLoading={loadingDirs}
                  />
                </Tooltip>
              </div>
            </FormControl>

            <FormControl display="flex" alignItems="center" gap={3}>
              <FormLabel htmlFor="disable-disk-check" mb={0}>
                Skip disk space check
              </FormLabel>
              <Switch
                id="disable-disk-check"
                isChecked={form.disableDiskCheck}
                onChange={(e) => setForm((p) => ({ ...p, disableDiskCheck: e.target.checked }))}
              />
            </FormControl>

            <Button type="submit" colorScheme="blue" isLoading={isSubmitting} alignSelf="flex-start">
              Start download
            </Button>
          </div>
        </form>
      </Surface>

      <DirectoryPickerDialog
        isOpen={picker.isOpen}
        onClose={picker.onClose}
        loading={loadingDirs}
        path={directories.path}
        entries={directories.entries}
        onNavigate={(next) => void loadDirs(next)}
        onSelect={(next) => {
          setForm((p) => ({ ...p, customPath: next }));
          picker.onClose();
        }}
      />
    </>
  );
}
