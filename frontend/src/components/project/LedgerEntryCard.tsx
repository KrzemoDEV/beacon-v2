import { useMutation } from "@tanstack/react-query";
import { Fragment, useRef, type ReactNode } from "react";
import { DECIDABLE, type LedgerEntry, ledgerApi } from "../../api/ledger";
import { bodyText } from "../../ledger";
import { ago } from "../../sessions";
import { charsOf } from "../../tldr";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, LockIcon, XIcon } from "../icons";
import { SummaryBlock } from "../tldr/SummaryBlock";
import { Button, StatusPill, Tag } from "../ui";
import { EntryBody } from "./EntryBody";
import { EntryLinks, type LedgerLookup } from "./EntryLinks";
import { EntryMenu } from "./EntryMenu";
import { LedgerTypeTag } from "./LedgerTypeTag";
import { entryState, statusWord, writer } from "./ledgerView";
import { refusalText } from "./refusal";
import { useRefreshProjectLedger } from "./refresh";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";

/** A session's short name for the provenance line: handoffs and status entries belong to one. */
function sessionTag(entry: LedgerEntry): string | null {
  const session = entry.provenance.session;
  return session && (entry.type === "handoff" || entry.type === "status") ? `s-${session.slice(0, 6)}` : null;
}

/** "claude-code on studio · claude-sonnet · 4 h ago · confidence high": who wrote it, with what, when. */
function Provenance({ entry }: { entry: LedgerEntry }) {
  const p = entry.provenance;
  const verdict = p.actor_kind === "human" && (entry.status === "accepted" || entry.status === "rejected");
  const parts: ReactNode[] = [
    verdict ? `${entry.status} by you` : writer(entry),
    p.model,
    sessionTag(entry),
    <time key="time" dateTime={p.time} title={new Date(p.time).toLocaleString()}>
      {ago(p.time)} ago
    </time>,
    entry.confidence ? `confidence ${entry.confidence}` : null,
  ].filter((part) => part !== null && part !== "");
  return (
    <span className="proj-le-prov">
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && " · "}
          {part}
        </Fragment>
      ))}
    </span>
  );
}

/**
 * One entry of a project's ledger: its type, status (a lamp and a word), subject, `#seq` and ⋯ menu;
 * the summary; its links; the text, cut to two lines; who wrote it and when; and Accept / Reject on a
 * proposal that waits. The left edge carries the state. Everything an agent wrote is plain text.
 *
 * `writable` is false for an archived project: its ledger is read-only, so no Accept, Reject or Retract.
 */
export function LedgerEntryCard({
  slug,
  entry,
  lookup,
  writable,
}: {
  slug: string;
  entry: LedgerEntry;
  lookup: LedgerLookup;
  writable: boolean;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjectLedger();
  const accept = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(accept);
  useKeepFocusWhenRemoved(reject);

  const waiting = lookup.pending.has(entry.id) && DECIDABLE.has(entry.type) && entry.status === "proposed";
  const state = entryState(entry, waiting && !entry.retracted);
  const word = statusWord(entry, state);
  const text = bodyText(entry);
  const hidden = entry.retracted || entry.quarantined;
  const canDecide = writable && waiting && !hidden;
  const canRetract = writable && !hidden && entry.type !== "retraction" && entry.type !== "checkpoint";

  const decide = useMutation({
    mutationFn: (verdict: "accept" | "reject") => ledgerApi[verdict](slug, entry.id),
    onSuccess: refresh,
    // Decided or retracted elsewhere meanwhile: the card is out of date, so read it again.
    onError: () => void refresh(),
  });
  const size = phone ? "lg" : "sm";

  return (
    <li
      id={`ledger-${entry.seq}`}
      className="proj-le"
      data-state={state}
      data-size={phone ? "lg" : "md"}
      data-focus-home
      tabIndex={-1}
    >
      <div className="proj-le-top">
        <span className="proj-le-type">
          <LedgerTypeTag type={entry.type} />
        </span>
        {word && (
          <span className="proj-le-status">
            <StatusPill tone={word.tone} label={word.label} />
          </span>
        )}
        {entry.subject && <span className="proj-le-subject">{entry.subject}</span>}
        <span className="proj-le-end">
          {entry.visibility !== "shared" && (
            <span className="proj-le-vis">
              <Tag icon={<LockIcon />}>{entry.visibility}</Tag>
            </span>
          )}
          <span className="proj-le-seq">#{entry.seq}</span>
          <EntryMenu slug={slug} entry={entry} canRetract={canRetract} />
        </span>
      </div>
      <p className="proj-le-summary">{entry.summary}</p>
      <EntryLinks entry={entry} lookup={lookup} />
      {/* A model may read only what agents may: the server refuses the others too. */}
      {!hidden && entry.visibility === "shared" && (
        <SummaryBlock
          kind="ledger_entry"
          source={`${slug}/${entry.id}`}
          chars={charsOf(entry.summary, text)}
          place="card"
          level={4}
          actionName={`Summarize #${entry.seq}`}
        />
      )}
      {text && <EntryBody text={text} />}
      <div className="proj-le-foot">
        <Provenance entry={entry} />
        {canDecide && (
          <span className="proj-le-actions">
            <Button
              ref={reject}
              variant="danger"
              size={size}
              block={phone}
              icon={<XIcon />}
              loading={decide.isPending && decide.variables === "reject"}
              aria-disabled={decide.isPending || undefined}
              aria-label={`Reject #${entry.seq}`}
              onClick={() => decide.mutate("reject")}
            >
              Reject
            </Button>
            <Button
              ref={accept}
              variant="primary"
              size={size}
              block={phone}
              icon={<CheckIcon />}
              loading={decide.isPending && decide.variables === "accept"}
              aria-disabled={decide.isPending || undefined}
              aria-label={`Accept #${entry.seq}`}
              onClick={() => decide.mutate("accept")}
            >
              Accept
            </Button>
          </span>
        )}
      </div>
      {decide.error && (
        <p role="alert" className="proj-le-error">
          {refusalText(decide.error, {
            already_decided: `#${entry.seq} was already decided. The list is up to date now.`,
            entry_retracted: `#${entry.seq} was retracted. The list is up to date now.`,
            project_archived: "This project is archived: its ledger is read-only.",
          })}
        </p>
      )}
    </li>
  );
}
