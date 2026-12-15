import { request } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type LedgerEntry = components["schemas"]["EntryOut"];
export type LedgerEntryIn = components["schemas"]["EntryIn"];
export type LedgerType = LedgerEntry["type"];
export type CurrentItem = components["schemas"]["CurrentOut"];
export type ReviewItem = components["schemas"]["ReviewItemOut"];
export type Quarantine = components["schemas"]["QuarantineOut"];
export type QuarantineIn = components["schemas"]["QuarantineIn"];
export type LedgerHealth = components["schemas"]["LedgerHealth"];
export type LedgerCounts = components["schemas"]["LedgerCountsOut"];
export type TypeCounts = components["schemas"]["TypeCountsOut"];
export type DigestPreview = components["schemas"]["DigestPreviewOut"];

/**
 * What the panel's form writes. Checkpoints and retractions are the server's;
 * an answer names the question it answers.
 */
export const WRITABLE_TYPES: LedgerEntryIn["type"][] = [
  "finding",
  "decision",
  "convention",
  "question",
  "answer",
  "status",
  "handoff",
];
export const DECIDABLE: ReadonlySet<string> = new Set(["decision", "convention"]);

const project = (slug: string) => `/api/projects/${encodeURIComponent(slug)}/ledger`;
const entry = (slug: string, id: string) => `${project(slug)}/entries/${encodeURIComponent(id)}`;

/** The status buckets the list can be filtered by (`status=`): what the server calls them. */
export type StatusBucket = "needs_you" | "accepted" | "rejected" | "hidden" | "decided";

export type TailParams = {
  /** Comma-separated entry types. */
  types?: string;
  status?: StatusBucket;
  /** Only entries older than this seq: the next page of a newest-first list. */
  before_seq?: number;
  limit?: number;
  /** Entry ids to load (link targets, at most 100). */
  ids?: readonly string[];
  /** Questions nobody answered yet. */
  unanswered?: boolean;
  /** Full-text search over the permanent log; the other filters and paging still apply. */
  q?: string;
};

/** How many entries a page of the ledger holds. */
export const LEDGER_PAGE = 50;

export const ledgerApi = {
  // Newest first: the panel shows the latest entries at the top.
  entries: (slug: string, { types, status, before_seq, ids, unanswered, q, limit = LEDGER_PAGE }: TailParams = {}) => {
    const query = new URLSearchParams({ order: "desc", limit: String(limit) });
    if (types) query.set("types", types);
    if (status) query.set("status", status);
    if (before_seq !== undefined) query.set("before_seq", String(before_seq));
    if (ids?.length) query.set("ids", ids.join(","));
    if (unanswered) query.set("unanswered", "true");
    if (q) query.set("q", q);
    return request<LedgerEntry[]>(`${project(slug)}/entries?${query}`);
  },
  // Type x status counts over the whole ledger (private and hidden entries included), or over what
  // the search `q` finds.
  counts: (slug: string, q?: string) =>
    request<LedgerCounts>(`${project(slug)}/counts${q ? `?${new URLSearchParams({ q })}` : ""}`),
  current: (slug: string) => request<CurrentItem[]>(`${project(slug)}/current`),
  // What every agent gets (shared entries only) in its sections; reading it moves no cursor.
  digestPreview: (slug: string, budget: number) =>
    request<DigestPreview>(
      `${project(slug)}/digest/preview?${new URLSearchParams({ budget_chars: String(budget) })}`,
    ),
  append: (slug: string, body: LedgerEntryIn) =>
    request<LedgerEntry>(`${project(slug)}/entries`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  accept: (slug: string, id: string, reason?: string) =>
    request<LedgerEntry>(`${entry(slug, id)}/accept`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || null }),
    }),
  reject: (slug: string, id: string, reason?: string) =>
    request<LedgerEntry>(`${entry(slug, id)}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason: reason || null }),
    }),
  retract: (slug: string, id: string, reason: string) =>
    request<LedgerEntry>(`${entry(slug, id)}/retract`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  review: () => request<ReviewItem[]>("/api/ledger/review"),
  health: () => request<LedgerHealth>("/api/ledger/health"),
  quarantines: () => request<Quarantine[]>("/api/ledger/quarantine"),
  quarantine: (body: QuarantineIn) =>
    request<Quarantine>("/api/ledger/quarantine", { method: "POST", body: JSON.stringify(body) }),
  lift: (quarantineId: string) =>
    request<Quarantine>(`/api/ledger/quarantine/${encodeURIComponent(quarantineId)}`, {
      method: "DELETE",
    }),
};

const ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";

/**
 * A new ULID: 10 characters of milliseconds, 16 random. The client picks an
 * entry's id so a retried request is stored once.
 */
export function newUlid(now: number = Date.now()): string {
  let time = "";
  for (let i = 0, t = now; i < 10; i++, t = Math.floor(t / 32)) {
    time = ULID_ALPHABET[t % 32] + time;
  }
  const random = crypto.getRandomValues(new Uint8Array(16));
  return time + Array.from(random, (byte) => ULID_ALPHABET[byte % 32]).join("");
}
