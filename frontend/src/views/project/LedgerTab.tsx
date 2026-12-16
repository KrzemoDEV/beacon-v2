import { useRef, useState, type FormEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import type { LedgerEntryIn } from "../../api/ledger";
import { ListIcon, LockIcon, PlusIcon } from "../../components/icons";
import { AddEntryModal } from "../../components/project/AddEntryModal";
import type { LedgerLookup } from "../../components/project/EntryLinks";
import { LedgerEntryCard } from "../../components/project/LedgerEntryCard";
import {
  STATUS_CHOICES,
  TYPE_TABS,
  TYPE_TAB_VALUES,
  type StatusChoice,
  type TypeTab,
  isDecidedProposal,
  missingTargets,
  statusOptions,
  tabCount,
  typesOf,
} from "../../components/project/ledgerView";
import { PageError } from "../../components/shell/PageError";
import { useKeepFocusWhenRemoved } from "../../components/useKeepFocus";
import { Button, Card, EmptyState, SearchField, Select, SegmentedTabs, Skeleton } from "../../components/ui";
import { useLedgerCounts, useLedgerCurrent, useLedgerEntries, useLedgerTargets } from "../../ledger";
import { useIsMobile } from "../../useIsMobile";

/** The value of a URL parameter when it is one of `allowed`; a stale or edited link falls back. */
function choice<T extends string>(raw: string | null, allowed: readonly T[], fallback: T): T {
  return allowed.find((value) => value === raw) ?? fallback;
}

const INITIAL_TYPE: Record<TypeTab, LedgerEntryIn["type"]> = {
  all: "finding",
  decisions: "decision",
  questions: "question",
  findings: "finding",
  handoffs: "handoff",
  status: "status",
  checkpoints: "finding",
};

/**
 * A button that clears a filter and goes away with it ("Clear search", "Show everything"): the
 * focus goes back to the ledger (`data-focus-home`) instead of the top of the page.
 */
function ClearButton({
  size,
  variant,
  onClick,
  children,
}: {
  size: "sm" | "lg";
  variant?: "ghost";
  onClick: () => void;
  children: ReactNode;
}) {
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <Button ref={button} size={size} variant={variant} onClick={onClick}>
      {children}
    </Button>
  );
}

/**
 * The project's ledger, newest first, a page at a time. The type tabs, the status and the search
 * live in the address (`?tab=ledger&type=decisions&status=needs_you&q=pool`), so a link opens the
 * same view and Back leaves it as it was. The counts on the tabs and in the status list are over
 * the whole ledger, from the server, not over what is loaded. Entries are agent-written text:
 * rendered as text only, never as markup or links.
 */
export function LedgerTab({ slug, archived }: { slug: string; archived: boolean }) {
  const phone = useIsMobile();
  const [params, setParams] = useSearchParams();
  const tab = choice(params.get("type"), TYPE_TAB_VALUES, "all");
  const status = choice<StatusChoice>(params.get("status"), STATUS_CHOICES, "any");
  const q = (params.get("q") ?? "").trim();
  const showDecided = params.get("decided") === "1";
  const [typed, setTyped] = useState(q);
  const [adding, setAdding] = useState(false);

  /** Filtering is not navigation: it replaces the history entry. `null` removes a parameter. */
  function change(updates: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(updates)) {
      if (value === null) next.delete(key);
      else next.set(key, value);
    }
    setParams(next, { replace: true });
  }

  // A search narrows the list and the counts alike: the tabs, the status and paging work as ever.
  const counts = useLedgerCounts(slug, q || undefined);
  const listed = useLedgerEntries(slug, {
    types: typesOf(tab) || undefined,
    status: status === "any" ? undefined : status,
    q: q || undefined,
  });
  const current = useLedgerCurrent(slug);

  const loaded = listed.data?.pages.flat() ?? [];
  const targets = useLedgerTargets(slug, missingTargets(loaded));
  const lookup: LedgerLookup = {
    byId: new Map([...(targets.data ?? []), ...loaded].map((entry) => [entry.id, entry])),
    bySeq: new Map([...(targets.data ?? []), ...loaded].map((entry) => [entry.seq, entry])),
    // The proposal stays `proposed` in the log forever (nothing is edited): it needs you only while
    // the compacted view lists it as its subject's pending one.
    pending: new Set((current.data ?? []).flatMap((item) => (item.pending ? [item.pending.id] : []))),
    current: new Map((current.data ?? []).map((item) => [item.subject, item])),
  };

  // Accepting a proposal appends an accepted copy, so the log holds the same text twice: the verdict
  // is the entry that counts and the decided proposal is left out unless asked for.
  const decidedCount = counts.data ? tabCount(counts.data, tab, "decided") : 0;
  const hideDecided = status === "any" && !showDecided;
  const shown = hideDecided ? loaded.filter((entry) => !isDecidedProposal(entry)) : loaded;
  const decidedSeqs = loaded.filter(isDecidedProposal).map((entry) => entry.seq);

  const query = listed;
  const filtered = tab !== "all" || status !== "any";
  const nothingAtAll = !filtered && !q && (counts.data ? counts.data.total === 0 : listed.data?.pages[0]?.length === 0);

  // The server counts the matches of the open tab and status; until its counts for this search are
  // in, the entries loaded so far stand in (more may follow).
  const matched = counts.data && !counts.isPlaceholderData;
  const matches = !matched
    ? shown.length
    : status === "any"
      ? tabCount(counts.data, tab, showDecided ? "all" : "any_status")
      : tabCount(counts.data, tab, status);
  const matchText = `${matches}${!matched && listed.hasNextPage ? "+" : ""} ${matches === 1 ? "match" : "matches"}`;

  const searching = Boolean(q) && !listed.isPending;
  function clearSearch() {
    setTyped("");
    change({ q: null });
  }

  function search(event: FormEvent) {
    event.preventDefault();
    change({ q: typed.trim() || null });
  }

  const addButton = (
    <Button variant={nothingAtAll ? "primary" : "secondary"} size={phone ? "lg" : "md"} icon={<PlusIcon />} aria-label="Add entry" onClick={() => setAdding(true)}>
      {phone && !nothingAtAll ? "Add" : "Add entry"}
    </Button>
  );

  if (nothingAtAll) {
    return (
      <>
        <Card>
          <EmptyState
            tone="projects"
            icon={<ListIcon />}
            title="No entries yet"
            actions={archived ? undefined : addButton}
          >
            Agents write here with <code>beacon-log</code> or the <code>ledger_append</code> MCP tool: findings, questions, handoffs
            and proposed decisions.{archived ? "" : " Record a decision yourself with Add entry."}
          </EmptyState>
        </Card>
        {adding && <AddEntryModal slug={slug} initialType={INITIAL_TYPE[tab]} recent={loaded} onClose={() => setAdding(false)} />}
      </>
    );
  }

  const tabs = (
    <SegmentedTabs
      label="Entry type"
      fill={false}
      value={tab}
      onChange={(value) => change({ type: value === "all" ? null : value })}
      items={TYPE_TABS.map((t) => ({
        value: t.value,
        label: t.label,
        count: counts.data ? tabCount(counts.data, t.value, "all") : undefined,
      }))}
    />
  );
  const statusSelect = (
    <Select
      label="Status"
      value={status}
      block={phone}
      onChange={(value) => change({ status: value === "any" ? null : value })}
      options={statusOptions(counts.data, tab)}
      footer={q ? "Matches of the search, for the type tab above" : "Totals over the whole ledger, for the type tab above"}
    />
  );
  const decidedToggle =
    status === "any" && decidedCount > 0 ? (
      <label className="proj-check">
        <input type="checkbox" checked={showDecided} onChange={(e) => change({ decided: e.target.checked ? "1" : null })} />
        {phone ? (
          <span>
            Decided<span className="visually-hidden"> proposals</span> ({decidedCount})
          </span>
        ) : (
          <span>
            Show the {decidedCount} decided {decidedCount === 1 ? "proposal" : "proposals"}
            {decidedSeqs.length === decidedCount && decidedCount <= 3 && ` (${decidedSeqs.map((n) => `#${n}`).join(", ")})`}
          </span>
        )}
      </label>
    ) : null;
  const searchBox = (
    <form role="search" className="proj-search" onSubmit={search}>
      <SearchField
        label="Search the ledger"
        value={typed}
        maxLength={200}
        shortcut="/"
        onChange={(value) => {
          setTyped(value);
          if (value === "" && q) change({ q: null });
        }}
      />
    </form>
  );

  return (
    <div className="proj-ledger" data-focus-home tabIndex={-1}>
      {phone ? (
        <>
          <div className="proj-toolbar">
            {searchBox}
            {!archived && addButton}
          </div>
          <div className="proj-scroll-x">{tabs}</div>
          <div className="proj-toolbar" data-row="status">
            {statusSelect}
            {decidedToggle}
          </div>
        </>
      ) : (
        <>
          <div className="proj-toolbar" data-row="tabs">
            {tabs}
            {decidedToggle}
          </div>
          <div className="proj-toolbar">
            {statusSelect}
            {searchBox}
            <span className="proj-toolbar-end">{!archived && addButton}</span>
          </div>
        </>
      )}

      {/* The status is on the page before there is a search to report, so its text is announced
          when it arrives; "Clear search" is outside it (a button is not part of the announcement). */}
      <div className="proj-search-status" data-idle={!searching || undefined}>
        <p className="proj-muted" role="status">
          {searching && `${matchText} for “${q}”`}
        </p>
        {searching && <ClearButton variant="ghost" size={phone ? "lg" : "sm"} onClick={clearSearch}>
            Clear search
          </ClearButton>}
      </div>

      {counts.error && (
        <PageError title="Could not load the counts" tone="waiting" error={counts.error} onRetry={() => void counts.refetch()}>
          The list below is not affected.
        </PageError>
      )}
      {current.error && (
        <PageError title="Could not read which proposals wait" tone="waiting" error={current.error} onRetry={() => void current.refetch()}>
          Accept and Reject are unavailable until it loads. The entries below are not affected.
        </PageError>
      )}
      {query.error && (
        <PageError title="Could not load the ledger" error={query.error} onRetry={() => void query.refetch()}>
          {loaded.length > 0 ? "What is shown is from the last time it loaded." : undefined}
        </PageError>
      )}
      {query.isPending && query.fetchStatus !== "idle" && <Skeleton kind="card" count={4} label="Loading the ledger" />}

      {!query.isPending && !query.error && shown.length === 0 && (
        <Card>
          <EmptyState
            size="sm"
            live
            title={q ? `Nothing matches “${q}”` : "No entries match these filters"}
            actions={
              <ClearButton
                size={phone ? "lg" : "sm"}
                onClick={() => {
                  setTyped("");
                  change({ type: null, status: null, q: null, decided: null });
                }}
              >
                {q ? "Clear search" : "Show everything"}
              </ClearButton>
            }
          >
            {q ? "The search reads summaries and texts of the log; live status entries are not searched." : "Change the type or the status to see more of the ledger."}
          </EmptyState>
        </Card>
      )}

      {shown.length > 0 && (
        <ul className="proj-ledger-list" aria-label="Ledger entries, newest first">
          {shown.map((entry) => (
            <LedgerEntryCard key={entry.id} slug={slug} entry={entry} lookup={lookup} writable={!archived} />
          ))}
        </ul>
      )}

      {listed.hasNextPage && (
        <div className="proj-more">
          <Button size={phone ? "lg" : "md"} block={phone} loading={listed.isFetchingNextPage} onClick={() => void listed.fetchNextPage()}>
            Show older entries
          </Button>
        </div>
      )}

      <p className="proj-note">
        <LockIcon />
        Append-only: nothing here is edited. A wrong entry is retracted, which appends a retraction.
      </p>
      {adding && <AddEntryModal slug={slug} initialType={INITIAL_TYPE[tab]} recent={loaded} onClose={() => setAdding(false)} />}
    </div>
  );
}
