import { useState } from "react";
import type { LedgerEntry } from "../../api/ledger";
import { useIsMobile } from "../../useIsMobile";
import { PlusIcon } from "../icons";
import { Button, ResponsiveOverlay, SearchField } from "../ui";
import { brief } from "./ledgerView";

/** How many candidates the list shows at once: enough to scroll, few enough to read. */
const SHOWN = 30;

/**
 * "+ Add" beside the "Refers to" chips: a list of the project's recent entries (`#seq type summary`)
 * to pick from, narrowed by what is typed (a number or a word). A popover on a desktop, a sheet on a
 * phone. Entries already chosen are left out.
 */
export function RefsPicker({
  entries,
  chosen,
  onPick,
  disabled,
}: {
  entries: readonly LedgerEntry[];
  chosen: readonly string[];
  onPick: (entry: LedgerEntry) => void;
  disabled: boolean;
}) {
  const phone = useIsMobile();
  const [query, setQuery] = useState("");
  const wanted = query.trim().toLowerCase().replace(/^#/, "");
  const matches = entries
    .filter((entry) => !chosen.includes(entry.id) && !entry.retracted)
    .filter((entry) => wanted === "" || String(entry.seq) === wanted || entry.summary.toLowerCase().includes(wanted))
    .slice(0, SHOWN);

  return (
    <ResponsiveOverlay
      title="Refer to an entry"
      width={380}
      onOpenChange={(open) => {
        if (!open) setQuery("");
      }}
      trigger={(props) => (
        <Button {...props} variant="ghost" size={phone ? "lg" : "sm"} icon={<PlusIcon />} aria-disabled={disabled || undefined}>
          Add
          <span className="visually-hidden"> a reference</span>
        </Button>
      )}
    >
      {({ close }) => (
        <div className="proj-refs-picker">
          <SearchField label="Find an entry" value={query} onChange={setQuery} placeholder="A number or a word" />
          {matches.length === 0 ? (
            <p className="proj-muted">No entry matches.</p>
          ) : (
            <ul className="proj-pick-list" aria-label="Entries">
              {matches.map((entry) => (
                <li key={entry.id}>
                  <button
                    type="button"
                    className="proj-pick-row"
                    onClick={() => {
                      onPick(entry);
                      close();
                    }}
                  >
                    <span className="proj-pick-label">
                      #{entry.seq} {entry.type}
                    </span>
                    <span className="proj-pick-text">{brief(entry.summary, 100)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </ResponsiveOverlay>
  );
}
