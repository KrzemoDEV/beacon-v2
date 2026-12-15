import { useRef, type KeyboardEvent, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import { ChipIcon } from "../../../components/knowledge/icons";
import { Card, SectionHeader, SegmentedTabs } from "../../../components/ui";
import type { MemoryFilters, Since } from "../../../kb";
import { useIsMobile } from "../../../useIsMobile";
import { MEMORY_KINDS } from "../../../components/knowledge/memory";

/** What the explorer lists: the retrieval memory or the shared KB pages. */
export type Browse = "memory" | "pages";

const SINCE_VALUES: readonly Since[] = ["day", "week"];

/**
 * The explorer's place in the address (`?tab=knowledge&browse=pages&item=…&q=…&kind=…`), so a link
 * opens the same list, filters, search and chunk or page. Switching lists drops everything else:
 * an id, a search or a filter of one list means nothing in the other. Changes replace the entry:
 * picking a chunk or ticking a filter is not a page of its own, so Back leaves the tab.
 */
export function useExplorerParams() {
  const [params, setParams] = useSearchParams();
  const browse: Browse = params.get("browse") === "pages" ? "pages" : "memory";
  const item = params.get("item");
  const query = params.get("q");
  const embedded = params.get("embedded");
  const since = params.get("from");
  const kinds = new Set(params.getAll("kind"));
  const filters: MemoryFilters = {
    // In the filter's order, so the same ticks make the same request.
    kinds: MEMORY_KINDS.filter((kind) => kinds.has(kind)),
    skipped: params.get("skipped") === "yes" ? true : null,
    embedded: embedded === "yes" ? true : embedded === "no" ? false : null,
    since: SINCE_VALUES.find((value) => value === since) ?? "any",
  };

  const update = (changes: Record<string, string | string[] | null>) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [key, value] of Object.entries(changes)) {
          next.delete(key);
          if (value === null) continue;
          for (const one of Array.isArray(value) ? value : [value]) next.append(key, one);
        }
        return next;
      },
      { replace: true },
    );
  const NONE = { item: null, q: null, kind: null, embedded: null, skipped: null, from: null };
  return {
    browse,
    item,
    /** The text that was searched for (or, in the pages list, filtered by); null: none. */
    query,
    filters,
    setBrowse: (to: Browse) => update({ ...NONE, browse: to === "memory" ? null : to }),
    setItem: (to: string | null) => update({ item: to }),
    // A new search or filter shows a different list: the open chunk may not be in it.
    setQuery: (to: string | null) => update({ q: to, item: null }),
    setFilters: (to: MemoryFilters) =>
      update({
        kind: to.kinds.length > 0 ? [...to.kinds] : null,
        skipped: to.skipped === true ? "yes" : null,
        embedded: to.embedded === null ? null : to.embedded ? "yes" : "no",
        from: to.since === "any" ? null : to.since,
        item: null,
      }),
    clearFilters: () => update({ kind: null, skipped: null, embedded: null, from: null, item: null }),
    /** The address of the list without the open item (the way back on a phone). */
    listSearch: () => {
      const next = new URLSearchParams(params);
      next.delete("item");
      return `?${next}`;
    },
  };
}

/** The filters that narrow the newest-first list (the search takes the kind only). */
export function isFiltered(filters: MemoryFilters): boolean {
  return filters.kinds.length > 0 || filters.skipped !== null || filters.embedded !== null || filters.since !== "any";
}

/**
 * Keyboard and Newer/Older navigation over the list's items: ↑/↓ on an item picks its neighbour
 * and moves focus to it, so the detail follows the focus.
 */
export function useListNav(ids: readonly string[], selected: string | null, select: (id: string) => void) {
  const list = useRef<HTMLOListElement>(null);
  const at = selected === null ? -1 : ids.indexOf(selected);
  const go = (index: number, focus: boolean) => {
    const id = ids[index];
    if (id === undefined) return;
    select(id);
    if (focus) {
      list.current?.querySelector<HTMLButtonElement>(`[data-item="${CSS.escape(id)}"]`)?.focus();
    }
  };
  return {
    list,
    previous: at > 0 ? () => go(at - 1, false) : null,
    next: at !== -1 && at < ids.length - 1 ? () => go(at + 1, false) : null,
    onKeyDown: (event: KeyboardEvent<HTMLButtonElement>, id: string) => {
      const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
      if (step === 0) return;
      event.preventDefault();
      go(ids.indexOf(id) + step, true);
    },
  };
}

/**
 * The explorer: a card with the list on the left and the picked item beside it (a desktop), or the
 * list and the item taking turns (a phone, where the item is a full page with its own way back).
 * The Memory | Shared pages switch is a filter, so it is a `SegmentedTabs`.
 */
export function ExplorerShell({
  label,
  title,
  caption,
  browse,
  counts,
  onBrowse,
  preview,
  list,
  detail,
  open,
  back,
}: {
  /** The region's name ("Memory", "Shared pages"). */
  label: string;
  title: string;
  caption: string;
  browse: Browse;
  counts: Partial<Record<Browse, number>>;
  onBrowse: (to: Browse) => void;
  /** The "Preview a prompt" button (a desktop; a phone has it under the list). */
  preview: ReactNode;
  list: ReactNode;
  detail: ReactNode;
  /** Something is picked: a phone shows it instead of the list. */
  open: boolean;
  /** The phone's way back to the list. */
  back: ReactNode;
}) {
  const phone = useIsMobile();
  const switcher = (
    <SegmentedTabs
      label="Browse"
      fill={phone}
      value={browse}
      onChange={(value) => onBrowse(value as Browse)}
      items={[
        { value: "memory", label: "Memory", count: counts.memory },
        { value: "pages", label: "Shared pages", count: counts.pages },
      ]}
    />
  );
  if (phone) {
    return (
      <section className="pk-explorer-phone" aria-label={label}>
        {open ? (
          <>
            {back}
            {detail}
          </>
        ) : (
          <>
            {switcher}
            {list}
          </>
        )}
      </section>
    );
  }
  return (
    <Card as="section" aria-label={label} className="pk-explorer">
      <SectionHeader tone="projects" icon={<ChipIcon />} title={title} caption={caption} end={<>{switcher}{preview}</>} />
      <div className="pk-explorer-cols">
        <div className="pk-explorer-list">{list}</div>
        <div className="pk-explorer-detail">{detail}</div>
      </div>
    </Card>
  );
}
