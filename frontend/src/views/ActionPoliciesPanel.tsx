import { useId, type ReactNode } from "react";
import type { ActionPolicy } from "../api/chat";
import { useActionPolicies } from "../chat";
import { FloorNote } from "../components/settings/FloorNote";
import { PolicyRow } from "../components/settings/PolicyRow";
import { LockIcon, ShieldIcon, GridIcon } from "../components/icons";
import { PageError } from "../components/shell";
import { Callout, Card, EmptyState, Lamp, SectionHeader, Skeleton, type Tone } from "../components/ui";
import { useIsMobile } from "../useIsMobile";

/** What each policy means, in the legend of the first group (a desktop reads it there). */
const LEGEND: { tone: Tone; word: string; text: string }[] = [
  { tone: "working", word: "Auto", text: "runs at once, in the chat turn" },
  { tone: "waiting", word: "Confirm", text: "waits for your Approve on its card" },
  { tone: "error", word: "Deny", text: "refused; the model is told" },
];

/**
 * Settings -> Actions: which of the chat's actions run by themselves, wait for a click, or are
 * refused (ADR-037). Two groups by the hard floor: bookkeeping (any policy) and the actions that
 * reach into a session (never Auto). A conversation that read session text never auto-runs
 * anything, whatever is chosen here: the callout says so first.
 */
export function ActionPoliciesPanel() {
  const query = useActionPolicies();
  const phone = useIsMobile();
  const floorNoteId = useId();
  const rows = query.data;

  return (
    <div className="settings-stack">
      <Callout tone="working" icon={<ShieldIcon />} title="Session text never runs anything by itself">
        A conversation that has read text reported by sessions always waits for your click, even under Auto.
      </Callout>
      {rows && rows.length === 0 ? (
        <Card>
          <EmptyState title="No chat actions to set" icon={<ShieldIcon />}>
            Beacon lists no actions the chat could take, so there is nothing to choose here. If you expected some, reload
            the page.
          </EmptyState>
        </Card>
      ) : rows ? (
        <>
          <PolicyGroup
            title="Bookkeeping"
            caption={phone ? "May run automatically" : "Changes Beacon's own records · may run automatically"}
            icon={<GridIcon />}
            tone="tasks"
            rows={rows.filter((row) => !row.hard_floor)}
            phone={phone}
          >
            {!phone && (
              <ul className="settings-legend" aria-label="What the policies mean">
                {LEGEND.map(({ tone, word, text }) => (
                  <li key={word}>
                    <Lamp tone={tone} halo />
                    <strong>{word}</strong> {text}
                  </li>
                ))}
              </ul>
            )}
          </PolicyGroup>
          <PolicyGroup
            title="Reaches into a session"
            caption={phone ? "Never automatic · tap the lock to see why" : "Never automatic"}
            icon={<LockIcon />}
            tone="neutral"
            rows={rows.filter((row) => row.hard_floor)}
            phone={phone}
            floorNoteId={floorNoteId}
          >
            {!phone && <FloorNote id={floorNoteId} />}
          </PolicyGroup>
        </>
      ) : query.isError ? (
        <PageError title="Could not load the action policies" error={query.error} onRetry={() => void query.refetch()} />
      ) : (
        <Card>
          <Skeleton kind="row" count={3} label="Loading the action policies" />
        </Card>
      )}
    </div>
  );
}

/** One group of actions as a card: header, what goes above the rows (legend, floor note), the rows. */
function PolicyGroup({
  title,
  caption,
  icon,
  tone,
  rows,
  phone,
  floorNoteId,
  children,
}: {
  title: string;
  caption: string;
  icon: ReactNode;
  tone: Tone;
  rows: ActionPolicy[];
  phone: boolean;
  floorNoteId?: string;
  children?: ReactNode;
}) {
  const titleId = useId();
  if (rows.length === 0) return null;
  return (
    <Card as="section" flush aria-labelledby={titleId} className="settings-group">
      <SectionHeader id={titleId} title={title} caption={caption} icon={icon} tone={tone} />
      {children}
      <ul className="settings-rows">
        {rows.map((row) => (
          <PolicyRow key={row.action} row={row} phone={phone} floorNoteId={floorNoteId} />
        ))}
      </ul>
    </Card>
  );
}
