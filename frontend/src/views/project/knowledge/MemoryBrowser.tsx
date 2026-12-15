import { useEffect, useRef, useState, type ReactNode } from "react";
import type { MemoryExclusion, MemoryKind } from "../../../api/kb";
import { ChunkRow } from "../../../components/knowledge/ChunkRow";
import { exclusionLabel, splitChunk } from "../../../components/knowledge/memory";
import { type QuarantineFacts, quarantineSentence } from "../../../ledger";
import { PageError, usePageTitle } from "../../../components/shell";
import { BackLink, Button, EmptyState, SearchField, Skeleton, Tag, formatCount } from "../../../components/ui";
import { useMemory, useMemorySearch } from "../../../kb";
import { useIsMobile } from "../../../useIsMobile";
import { ChunkPanel } from "./ChunkPanel";
import { ExplorerShell, isFiltered, useExplorerParams, useListNav, type Browse } from "./Explorer";
import { MemoryFilterBar } from "./MemoryFilterBar";

// The server's bound for a query (MAX_QUERY in backend/src/beacon/api/knowledge.py).
const MAX_QUERY = 500;

// The search's `mode` in words; an unknown one is shown as the server sent it.
const MODES: Record<string, string> = {
  hybrid: "Hybrid: by meaning and by words",
  text_only: "Full text only: by words",
};

/** One row of the list: a chunk from the newest-first list or a search hit. */
interface Row {
  id: number;
  kind: MemoryKind;
  text: string;
  at: string;
  score?: number;
  embedded?: boolean;
  visibility?: string | null;
  excluded?: MemoryExclusion[];
  /** Since when, by whom and why the source is quarantined (all null when it is not). */
  quarantine?: QuarantineFacts;
}

/**
 * The search box of the memory: Enter (or Search) asks the server, like the chat does; the words are
 * kept in the address, so a link opens the same hits and Back restores them. Clear empties the box
 * and its button goes with the search, so the focus goes to the box.
 */
function SearchForm({ initial, onSearch, onClear }: { initial: string; onSearch: (q: string) => void; onClear: () => void }) {
  const [draft, setDraft] = useState(initial);
  // The address changed (Back, a link): the box shows what it now holds. Adjusting state while
  // rendering is React's way to follow a prop without an effect.
  const [seen, setSeen] = useState(initial);
  if (seen !== initial) {
    setSeen(initial);
    setDraft(initial);
  }
  const input = useRef<HTMLInputElement>(null);
  const phone = useIsMobile();
  const size = phone ? "lg" : "md";
  return (
    <form
      role="search"
      aria-label="Search the memory"
      className="pk-search"
      onSubmit={(event) => {
        event.preventDefault();
        const q = draft.trim();
        if (q !== "") onSearch(q);
      }}
    >
      <SearchField
        ref={input}
        label="Search like the chat does"
        placeholder="Search like the chat does"
        value={draft}
        maxLength={MAX_QUERY}
        shortcut={phone ? undefined : "/"}
        block
        onChange={setDraft}
      />
      {!phone && (
        <Button type="submit" size={size} disabled={draft.trim() === ""}>
          Search
        </Button>
      )}
      {initial !== "" && (
        <Button
          variant="ghost"
          size={size}
          onClick={() => {
            setDraft("");
            input.current?.focus();
            onClear();
          }}
        >
          Clear
        </Button>
      )}
    </form>
  );
}

/** The tags under a row: visibility, "waiting for the worker", and why search skips it. */
function rowTags(row: Row): ReactNode {
  const skipped = row.excluded && row.excluded.length > 0;
  if (!skipped && row.embedded !== false && !row.visibility) return null;
  return (
    <>
      {row.visibility && <Tag>{row.visibility}</Tag>}
      {row.embedded === false && <Tag tone="waiting">waiting for the worker</Tag>}
      {skipped && (
        <Tag tone="error" title={(row.quarantine && quarantineSentence(row.quarantine)) ?? undefined}>
          {exclusionLabel(row.excluded ?? [])}
        </Tag>
      )}
    </>
  );
}

/**
 * The project's retrieval memory: search, filters (kind chips, state chips, a time range), the
 * chunks (or what a search finds) and the picked chunk in full, side by side on a desktop and as a
 * page of its own on a phone. Search, filters and the open chunk are all in the address. Filters
 * other than the kind narrow the list; a search, like the chat's, takes the kind only.
 */
export function MemoryBrowser({
  slug,
  name,
  preview,
  counts,
}: {
  slug: string;
  name: string;
  preview: ReactNode;
  counts: Partial<Record<Browse, number>>;
}) {
  const phone = useIsMobile();
  const { item, query, filters, setItem, setQuery, setFilters, clearFilters, setBrowse, listSearch } = useExplorerParams();
  const searched = query;
  const list = useMemory(slug, filters, searched === null);
  const search = useMemorySearch(slug, searched, filters.kinds);

  const rows: Row[] =
    searched === null
      ? (list.data?.pages.flatMap((page) => page.chunks) ?? []).map((chunk) => ({
          id: chunk.id,
          kind: chunk.kind,
          text: chunk.preview,
          at: chunk.source_at,
          embedded: chunk.embedded,
          visibility: chunk.visibility,
          excluded: chunk.excluded,
          quarantine: chunk,
        }))
      : (search.data?.hits ?? []).map((hit) => ({
          id: hit.id,
          kind: hit.kind,
          text: hit.content,
          at: hit.source_at,
          score: hit.score,
        }));
  const picked = item !== null && /^\d+$/.test(item) ? Number(item) : null;
  // A desktop shows the newest chunk beside the list until another is picked; a phone shows the
  // list until one is.
  const selected = picked ?? (phone ? null : (rows[0]?.id ?? null));
  const listNav = useListNav(
    rows.map((row) => String(row.id)),
    selected === null ? null : String(selected),
    setItem,
  );
  // A phone shows the chunk as a page: its title is the top bar's.
  usePageTitle(phone && selected !== null ? `Chunk #${selected}` : null);

  // After older chunks load, the focus goes to the first of them: "Load older" may be gone by then.
  const [focusItem, setFocusItem] = useState<number | null>(null);
  useEffect(() => {
    if (focusItem === null) return;
    listNav.list.current?.querySelector<HTMLButtonElement>(`[data-item="${focusItem}"]`)?.focus();
    setFocusItem(null);
  }, [focusItem, listNav.list]);

  const active = searched === null ? list : search;
  const total = list.data?.pages[0]?.total;

  const listBody = (() => {
    if (active.error && !(searched === null && list.isFetchNextPageError)) {
      return (
        <PageError
          title={searched === null ? "Could not load the memory" : "The search failed"}
          error={active.error}
          onRetry={() => void active.refetch()}
        />
      );
    }
    if (active.isPending) return <Skeleton kind="row" count={4} label="Loading the memory" />;
    if (rows.length === 0) {
      return (
        <EmptyState
          tone="projects"
          size="sm"
          live
          title={searched !== null ? "Nothing found" : isFiltered(filters) ? "No chunk passes these filters" : "Nothing is kept yet"}
          actions={
            searched === null && isFiltered(filters) ? (
              <Button
                variant="ghost"
                size={phone ? "lg" : "sm"}
                onClick={(event) => {
                  // The button goes with the filters: the focus goes to the first kind chip.
                  event.currentTarget.closest("section")?.querySelector<HTMLElement>("[role='group'] button")?.focus();
                  clearFilters();
                }}
              >
                Clear filters
              </Button>
            ) : undefined
          }
        >
          {searched !== null
            ? "No kept chunk matches, or every match is one search skips."
            : isFiltered(filters)
              ? "Loosen a filter to see more."
              : "Chunks are cut as sessions run, tasks finish and entries are written."}
        </EmptyState>
      );
    }
    return (
      <ol className="pk-items" ref={listNav.list}>
        {rows.map((row) => {
          const { title, body } = splitChunk(row.text, slug);
          return (
            <li key={row.id}>
              <ChunkRow
                id={row.id}
                kind={row.kind}
                title={title}
                preview={body || title}
                at={row.at}
                score={row.score}
                tags={rowTags(row)}
                selected={selected === row.id}
                onSelect={() => setItem(String(row.id))}
                onKeyDown={(event) => listNav.onKeyDown(event, String(row.id))}
              />
            </li>
          );
        })}
      </ol>
    );
  })();

  const meta =
    searched === null
      ? `${formatCount(rows.length)} loaded${total !== undefined ? ` · ${formatCount(total)} in total` : ""}`
      : search.data
        ? `${formatCount(search.data.hits.length)} ${search.data.hits.length === 1 ? "hit" : "hits"} · ${MODES[search.data.mode] ?? search.data.mode}${search.data.note ? `. ${search.data.note}` : ""}`
        : "Searching…";

  const listColumn = (
    <>
      <MemoryFilterBar
        slug={slug}
        search={
          <SearchForm
            initial={searched ?? ""}
            onSearch={setQuery}
            onClear={() => setQuery(null)}
          />
        }
        filters={filters}
        searching={searched !== null}
        onChange={setFilters}
        onClear={clearFilters}
      />
      <p className="pk-meta-row" aria-live="polite">
        <span>{meta}</span>
        {searched === null && <span>newest first</span>}
      </p>
      {listBody}
      {searched === null && list.hasNextPage && (
        <div className="pk-more-row">
          <Button
            size={phone ? "lg" : "md"}
            block={phone}
            loading={list.isFetchingNextPage}
            onClick={() =>
              void list.fetchNextPage().then((result) => {
                const loaded = result.data?.pages.at(-1)?.chunks[0];
                if (loaded && !result.isError) setFocusItem(loaded.id);
              })
            }
          >
            Load older
          </Button>
          {list.isFetchNextPageError && (
            <p role="alert" className="pk-error">
              {list.error?.message}
            </p>
          )}
        </div>
      )}
    </>
  );

  return (
    <ExplorerShell
      label="Memory"
      title="Memory explorer"
      caption="What agents can recall for this project · newest first"
      browse="memory"
      counts={counts}
      onBrowse={setBrowse}
      preview={preview}
      open={phone && selected !== null}
      back={<BackLink to={{ search: listSearch() }} replace>{`Memory · ${name}`}</BackLink>}
      list={listColumn}
      detail={
        selected === null ? (
          <EmptyState size="sm" title="Nothing to open">
            A chunk you pick from the list is read in full here.
          </EmptyState>
        ) : (
          <ChunkPanel slug={slug} id={selected} onNewer={listNav.previous} onOlder={listNav.next} />
        )
      }
    />
  );
}
