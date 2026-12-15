import { keepPreviousData, useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { LEDGER_PAGE, type LedgerEntry, type TailParams, ledgerApi } from "./api/ledger";
import { ago } from "./sessions";

// Everything under ["ledger"]: a `ledger` frame from the stream (ids only)
// invalidates the lot and whatever is on screen is re-read.
export const ledgerKey = ["ledger"] as const;
export const ledgerEntriesKey = (slug: string, params: TailParams) =>
  ["ledger", slug, "entries", params] as const;
export const ledgerCountsKey = (slug: string, q?: string) => ["ledger", slug, "counts", q ?? ""] as const;
export const ledgerTargetsKey = (slug: string, ids: readonly string[]) =>
  ["ledger", slug, "targets", ids] as const;
export const ledgerCurrentKey = (slug: string) => ["ledger", slug, "current"] as const;
export const ledgerDigestKey = (slug: string, budget: number) =>
  ["ledger", slug, "digest", budget] as const;
export const reviewKey = ["ledger", "review"] as const;
export const ledgerHealthKey = ["ledger", "health"] as const;
export const quarantinesKey = ["ledger", "quarantine"] as const;

/**
 * The ledger newest first, a page at a time: `fetchNextPage` loads the entries older than the last
 * one loaded (`before_seq`), so a new entry never shifts what is already on screen.
 */
export function useLedgerEntries(slug: string, params: Omit<TailParams, "before_seq" | "limit">) {
  return useInfiniteQuery({
    queryKey: ledgerEntriesKey(slug, params),
    queryFn: ({ pageParam }) => ledgerApi.entries(slug, { ...params, before_seq: pageParam }),
    initialPageParam: undefined as number | undefined,
    // A full page may have an older one; the entries are newest first, so the last is the oldest.
    getNextPageParam: (last) => (last.length < LEDGER_PAGE ? undefined : last[last.length - 1]?.seq),
  });
}

/** The questions nobody has answered yet: what an answer can answer. */
export function useUnansweredQuestions(slug: string, enabled: boolean) {
  return useQuery({
    queryKey: ["ledger", slug, "unanswered"] as const,
    queryFn: () => ledgerApi.entries(slug, { types: "question", unanswered: true }),
    enabled,
  });
}

/**
 * The counts of every type x status over the whole ledger (the type tabs and the status select), or
 * over the entries a search finds when `q` is given.
 */
export function useLedgerCounts(slug: string, q?: string) {
  return useQuery({
    queryKey: ledgerCountsKey(slug, q),
    queryFn: () => ledgerApi.counts(slug, q),
    // Typing another search keeps the last counts on the tabs until the new ones arrive.
    placeholderData: keepPreviousData,
  });
}

/** The entries an entry links to (what it supersedes, answers or was made from), read by id. */
export function useLedgerTargets(slug: string, ids: readonly string[]) {
  return useQuery({
    queryKey: ledgerTargetsKey(slug, ids),
    queryFn: () => ledgerApi.entries(slug, { ids, limit: ids.length }),
    enabled: ids.length > 0,
  });
}

export function useLedgerCurrent(slug: string) {
  return useQuery({ queryKey: ledgerCurrentKey(slug), queryFn: () => ledgerApi.current(slug) });
}

export function useDigestPreview(slug: string, budget: number) {
  return useQuery({
    queryKey: ledgerDigestKey(slug, budget),
    queryFn: () => ledgerApi.digestPreview(slug, budget),
    // Choosing another budget keeps the digest on screen until the new one is read.
    placeholderData: keepPreviousData,
  });
}

export function useReviewQueue() {
  return useQuery({ queryKey: reviewKey, queryFn: ledgerApi.review });
}

export function useLedgerHealth() {
  // Rows stranded in the default partition appear with nothing on the
  // stream to announce them going away again, so this is also polled.
  return useQuery({ queryKey: ledgerHealthKey, queryFn: ledgerApi.health, refetchInterval: 60_000 });
}

export function useQuarantines() {
  return useQuery({ queryKey: quarantinesKey, queryFn: ledgerApi.quarantines });
}

/** After any ledger write from the panel: every ledger query and the audit log. */
export function useRefreshLedger() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ledgerKey }),
      queryClient.invalidateQueries({ queryKey: ["audit"] }),
    ]);
}

/** Who wrote it, as the panel shows it: "human", or "agent on mac-mini (codex)". */
export function authorLabel(entry: LedgerEntry): string {
  const p = entry.provenance;
  if (p.actor_kind === "human") return "human";
  if (p.actor_kind === "system") return "Beacon";
  const where = p.machine ? ` on ${p.machine}` : "";
  return `${p.agent ?? "agent"}${where}`;
}

/** The text parts of a body, joined: the only parts the panel renders. */
export function bodyText(entry: Pick<LedgerEntry, "body">): string {
  return entry.body
    .filter((part) => part.kind === "text" && typeof part.text === "string")
    .map((part) => part.text as string)
    .join("\n\n");
}

/** The live quarantine on this source, if any. */
export function liveQuarantine<T extends { source_kind: string; source_id: string; lifted_at: string | null }>(
  quarantines: T[] | undefined,
  kind: "machine" | "session",
  id: string,
): T | undefined {
  return quarantines?.find((q) => q.source_kind === kind && q.source_id === id && !q.lifted_at);
}

/** What an entry or a memory chunk says of the quarantine that hides it (all null when none does). */
export type QuarantineFacts = Pick<LedgerEntry, "quarantined_reason" | "quarantined_at" | "quarantined_by">;

/** Who quarantined the source, in the panel's words ("you" for its user); null when unknown. */
function quarantinedBy(kind: string | null): string | null {
  if (kind === "human") return "you";
  if (kind === "orchestrator") return "the chat";
  return kind;
}

/** What follows "Quarantined 3 h ago": ` by you: “leaked a token”.` */
export function quarantineTail(facts: QuarantineFacts): string {
  const by = quarantinedBy(facts.quarantined_by);
  const reason = facts.quarantined_reason?.trim();
  return `${by ? ` by ${by}` : ""}${reason ? `: “${reason}”.` : "."}`;
}

/** `Quarantined 3 h ago by you: “leaked a token”.` (for a tooltip); null when nothing is quarantined. */
export function quarantineSentence(facts: QuarantineFacts, now: number = Date.now()): string | null {
  if (!facts.quarantined_at) return null;
  return `Quarantined ${ago(facts.quarantined_at, now)} ago${quarantineTail(facts)}`;
}
