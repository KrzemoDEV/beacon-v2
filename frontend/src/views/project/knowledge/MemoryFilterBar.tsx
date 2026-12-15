import { useId, useRef, type ReactNode } from "react";
import { FunnelIcon } from "../../../components/knowledge/icons";
import { KIND_ROW_LABEL, KIND_TONE, MEMORY_KINDS } from "../../../components/knowledge/memory";
import { Button, FilterChip, ResponsiveOverlay, Select, type SelectItem } from "../../../components/ui";
import { useKnowledgeInventory, type MemoryFilters, type Since } from "../../../kb";
import { useIsMobile } from "../../../useIsMobile";
import { isFiltered } from "./Explorer";

const SINCE_ITEMS: SelectItem[] = [
  { value: "any", label: "Any time" },
  { value: "day", label: "Last 24 h" },
  { value: "week", label: "Last 7 days" },
];

/** How many of the filters other than the kind are on: the number on the phone's Filters button. */
function stateFilters(filters: MemoryFilters): number {
  return [filters.skipped !== null, filters.embedded !== null, filters.since !== "any"].filter(Boolean).length;
}

/**
 * The filters of the newest-first list, as chips: the kind (several at once), the embedding and
 * search state, and how far back. A search takes the kind only (it ranks by the query), so while
 * one is shown the state filters are off and say so. Every change goes to the address through
 * `onChange`. Counts are the project's totals from the inventory. On a phone the kinds are a strip
 * under the search box and the rest sit behind a Filters button that opens a sheet.
 */
export function MemoryFilterBar({
  slug,
  search,
  filters,
  searching,
  onChange,
  onClear,
}: {
  slug: string;
  /** The search box: on a phone it shares a row with the Filters button, so the bar places it. */
  search: ReactNode;
  filters: MemoryFilters;
  searching: boolean;
  onChange: (filters: MemoryFilters) => void;
  onClear: () => void;
}) {
  const phone = useIsMobile();
  const inventory = useKnowledgeInventory(slug).data;
  const rows = new Map(inventory?.memory.map((row) => [row.kind, row]));
  const sum = (pick: (row: { total: number; pending: number; skipped: number }) => number) =>
    [...rows.values()].reduce((a, row) => a + pick(row), 0);
  const counted = inventory !== undefined;
  const size = phone ? "lg" : "md";
  // The kinds the project has; every kind until the inventory is in.
  const kinds = counted ? MEMORY_KINDS.filter((kind) => rows.has(kind)) : MEMORY_KINDS;
  const hintId = useId();
  const chips = useRef<HTMLDivElement>(null);
  const done = useRef<HTMLButtonElement>(null);
  // Clear removes its own button: the focus goes to the first chip (a phone: to Done, in the sheet).
  const clearAndKeepFocus = (target: "chips" | "done") => {
    (target === "chips" ? chips.current?.querySelector("button") : done.current)?.focus();
    onClear();
  };

  const kindChips = (
    <div className="pk-chips" role="group" aria-label="Kind" ref={chips}>
      {kinds.map((kind) => (
        <FilterChip
          key={kind}
          size={size}
          tone={KIND_TONE[kind]}
          label={KIND_ROW_LABEL[kind]}
          count={counted ? (rows.get(kind)?.total ?? 0) : undefined}
          on={filters.kinds.includes(kind)}
          onChange={(on) =>
            onChange({
              ...filters,
              // In the filter's order, so the same ticks make the same request.
              kinds: MEMORY_KINDS.filter((k) => (k === kind ? on : filters.kinds.includes(k))),
            })
          }
        />
      ))}
    </div>
  );

  const total = sum((row) => row.total);
  const pending = sum((row) => row.pending);
  const skipped = sum((row) => row.skipped);
  const stateChips = (
    // A search ranks by the query and takes the kind only: the state filters wait.
    <fieldset className="pk-chip-set" disabled={searching} aria-describedby={searching ? hintId : undefined}>
      <legend className="pk-kicker">State</legend>
      <div className="pk-chips">
        <FilterChip
          size={size}
          tone="done"
          label="Embedded"
          count={counted ? total - pending : undefined}
          on={filters.embedded === true}
          onChange={(on) => onChange({ ...filters, embedded: on ? true : null })}
        />
        <FilterChip
          size={size}
          tone="waiting"
          label="Waiting for the worker"
          count={counted ? pending : undefined}
          on={filters.embedded === false}
          onChange={(on) => onChange({ ...filters, embedded: on ? false : null })}
        />
        <FilterChip
          size={size}
          tone="error"
          label="Skipped by search"
          count={counted ? skipped : undefined}
          on={filters.skipped === true}
          onChange={(on) => onChange({ ...filters, skipped: on ? true : null })}
        />
      </div>
    </fieldset>
  );
  const since = (
    <Select
      label="From"
      block={phone}
      disabled={searching}
      value={filters.since}
      options={SINCE_ITEMS}
      onChange={(value) => onChange({ ...filters, since: value as Since })}
    />
  );
  const clear = isFiltered(filters) && (
    <Button variant="ghost" size={phone ? "lg" : "sm"} onClick={() => clearAndKeepFocus(phone ? "done" : "chips")}>
      Clear
    </Button>
  );
  const hint = searching && (
    <p id={hintId} className="pk-note">
      A search filters by kind only.
    </p>
  );

  if (phone) {
    const on = stateFilters(filters);
    return (
      <>
        <div className="pk-search-row">
          {search}
          <ResponsiveOverlay
            title="Filters"
            trigger={(props) => (
              <Button {...props} size="lg" iconOnly icon={<FunnelIcon />} aria-label={on > 0 ? `Filters (${on} on)` : "Filters"} />
            )}
          >
            {({ close }) => (
              <div className="pk-filter-sheet">
                {stateChips}
                {since}
                {hint}
                <div className="pk-filter-sheet-actions">
                  {clear}
                  <Button ref={done} variant="primary" size="lg" onClick={close}>
                    Done
                  </Button>
                </div>
              </div>
            )}
          </ResponsiveOverlay>
        </div>
        {kinds.length > 0 && kindChips}
      </>
    );
  }
  return (
    <>
      {search}
      <div className="pk-filters">
      {kinds.length > 0 && (
        <div className="pk-filter-row">
          <span className="pk-kicker" aria-hidden="true">
            Kind
          </span>
          {kindChips}
        </div>
      )}
      <div className="pk-filter-row">{stateChips}</div>
      <div className="pk-filter-row pk-filter-end">
        {since}
        {clear}
        {hint}
      </div>
      </div>
    </>
  );
}
