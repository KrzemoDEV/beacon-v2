import { vi } from "vitest";
import type { CurrentItem, LedgerCounts, LedgerEntry, TypeCounts } from "../../api/ledger";
import { LEDGER_PAGE } from "../../api/ledger";
import type { Project } from "../../api/client";
import { json, ledgerEntry, project } from "../../test/fakes";

/** A request the panel made, for the assertions: its method, path, query and parsed JSON body. */
export type Call = { method: string; path: string; query: URLSearchParams; body: Record<string, unknown> | undefined };

type Reply = Response | unknown;
type Handler = (call: Call) => Reply | Promise<Reply>;

const EMPTY: TypeCounts = { all: 0, any_status: 0, needs_you: 0, accepted: 0, rejected: 0, hidden: 0, decided: 0 };

/** The counts of a ledger: per type, what the test sets; every other type is zero. */
export function counts(by: Partial<Record<LedgerEntry["type"], Partial<TypeCounts>>>, total?: number): LedgerCounts {
  const types: LedgerEntry["type"][] = ["finding", "decision", "convention", "question", "answer", "status", "handoff", "checkpoint", "retraction"];
  const by_type = Object.fromEntries(types.map((type) => [type, { ...EMPTY, ...by[type] }]));
  const sum = Object.values(by_type).reduce((n, c) => n + c.all, 0);
  return { total: total ?? sum, last_recorded_at: null, by_type };
}

/** A current-view item for a subject. */
export function subject(name: string, fields: Partial<CurrentItem> = {}): CurrentItem {
  return { subject: name, kb_ref: null, accepted: null, pending: null, latest: null, latest_seq: 1, latest_type: "decision", ...fields };
}

/** A decision or convention entry with a stable id from its seq. */
export const ulid = (seq: number) => `01J${String(seq).padStart(23, "A")}`.slice(0, 26);
export function decision(seq: number, fields: Partial<LedgerEntry> = {}): LedgerEntry {
  return ledgerEntry({ id: ulid(seq), seq, type: "decision", subject: `subject/${seq}`, status: "accepted", summary: `Decision ${seq}`, ...fields });
}
export function human(): LedgerEntry["provenance"] {
  return { ...ledgerEntry().provenance, actor_kind: "human", agent: null, machine: null, machine_id: null, session: null, trust: "human" };
}

type Options = {
  project?: Project;
  /** Newest first, as the API lists them; filtered here by `types`, `status`, `before_seq`, `ids` and `unanswered`. */
  entries?: LedgerEntry[];
  counts?: LedgerCounts;
  current?: CurrentItem[];
  /** Replaces or adds a route: "METHOD /path" (the query is not part of the key). */
  routes?: Record<string, Handler>;
};

/**
 * Stubs `fetch` for a project page at `demo`: the project, its sessions, and a ledger that filters like the
 * server does. Anything the test wants to change or add goes in `routes`. Returns the calls made, in order.
 */
export function serveProject({ project: own = project(), entries = [], counts: totals, current = [], routes = {} }: Options = {}): Call[] {
  const calls: Call[] = [];
  const slug = own.slug;
  const base = `/api/projects/${slug}`;

  const list: Handler = ({ query }) => {
    let shown = entries;
    const ids = query.get("ids")?.split(",");
    if (ids) return shown.filter((e) => ids.includes(e.id));
    const types = query.get("types")?.split(",");
    if (types) shown = shown.filter((e) => types.includes(e.type));
    const status = query.get("status");
    if (status === "needs_you") shown = shown.filter((e) => current.some((c) => c.pending?.id === e.id));
    else if (status) shown = shown.filter((e) => e.status === status);
    if (query.get("unanswered") === "true") shown = shown.filter((e) => e.type === "question" && e.answered_by_seqs.length === 0);
    const before = query.get("before_seq");
    if (before) shown = shown.filter((e) => e.seq < Number(before));
    return shown.slice(0, Number(query.get("limit") ?? LEDGER_PAGE));
  };
  const defaults: Record<string, Handler> = {
    [`GET ${base}`]: () => own,
    [`GET /api/sessions`]: () => [],
    [`GET /api/tasks`]: () => [],
    [`GET ${base}/ledger/entries`]: list,
    [`GET ${base}/ledger/counts`]: () => totals ?? counts({}, entries.length),
    [`GET ${base}/ledger/current`]: () => current,
    [`GET ${base}/ledger/search`]: ({ query }) =>
      entries.filter((e) => e.summary.toLowerCase().includes((query.get("q") ?? "").toLowerCase())),
    [`GET /api/ledger/review`]: () => [],
  };

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = new URL(input, "http://panel.test");
      const method = init?.method ?? "GET";
      const call: Call = { method, path: url.pathname, query: url.searchParams, body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : undefined };
      calls.push(call);
      const handler = routes[`${method} ${url.pathname}`] ?? defaults[`${method} ${url.pathname}`];
      if (!handler) return json(404, { detail: `no route ${method} ${url.pathname}` });
      const reply = await handler(call);
      return reply instanceof Response ? reply : json(200, reply);
    }),
  );
  return calls;
}

/** The calls to one route, by method and path. */
export function callsTo(calls: readonly Call[], method: string, path: string): Call[] {
  return calls.filter((c) => c.method === method && c.path === path);
}
