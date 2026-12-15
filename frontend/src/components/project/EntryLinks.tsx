import type { ReactNode } from "react";
import { DECIDABLE, type CurrentItem, type LedgerEntry } from "../../api/ledger";
import { ago } from "../../sessions";
import { brief, writer } from "./ledgerView";
import { QuarantineNote } from "../QuarantineNote";

/** What the cards need to name the entries they point at: the loaded ones and the link targets read by id. */
export type LedgerLookup = {
  byId: ReadonlyMap<string, LedgerEntry>;
  bySeq: ReadonlyMap<number, LedgerEntry>;
  /** The ids of the proposals waiting in their subject's pending slot (the review queue's). */
  pending: ReadonlySet<string>;
  /** The compacted view by subject: what is in force, what waits, the KB page. */
  current: ReadonlyMap<string, CurrentItem>;
};

const Seq = ({ n }: { n: number }) => <b>#{n}</b>;

/** `#101 Round invoice totals once…`, or the fallback while the entry is not known (it was never loaded). */
function Target({ id, lookup }: { id: string; lookup: LedgerLookup }) {
  const target = lookup.byId.get(id);
  return target ? (
    <>
      <Seq n={target.seq} /> <em>{brief(target.summary)}</em>
    </>
  ) : (
    <em>an earlier entry</em>
  );
}

/** "you, 11 h ago": who and when, for an entry that is loaded (a verdict, an answer, a retraction). */
function Who({ entry }: { entry: LedgerEntry | undefined }) {
  if (!entry) return null;
  return (
    <>
      {" · "}
      {writer(entry)}, <time dateTime={entry.provenance.time}>{ago(entry.provenance.time)} ago</time>
    </>
  );
}

/**
 * The links of one entry, each as a line: what it supersedes, answers, retracts or was made from,
 * and the other direction (retracted by, answered by, decided by, a proposal that would replace
 * it). Entry text is shown as text only.
 */
export function EntryLinks({ entry, lookup }: { entry: LedgerEntry; lookup: LedgerLookup }) {
  const lines: ReactNode[] = [];
  const add = (key: string, node: ReactNode) => lines.push(<span key={key}>{node}</span>);

  if (entry.type === "retraction") {
    for (const id of entry.supersedes) {
      add(`retracts-${id}`, <>Retracts <Target id={id} lookup={lookup} /></>);
    }
  }
  if (entry.answers) add("answers", <>Answers <Target id={entry.answers} lookup={lookup} /></>);
  if (entry.type === "checkpoint" && entry.covers_until_seq !== null) {
    add("covers", <>Covers up to <Seq n={entry.covers_until_seq} /></>);
  }
  if (DECIDABLE.has(entry.type)) {
    // A verdict supersedes the proposal it was made from; that is the "From" line, not a replacement.
    const origin = entry.derived_from[0];
    if (origin) {
      const proposal = lookup.byId.get(origin);
      add(
        "from",
        proposal ? (
          <>
            From <Seq n={proposal.seq} />, proposed by {writer(proposal)} {ago(proposal.provenance.time)} ago
          </>
        ) : (
          <>From an earlier proposal</>
        ),
      );
    }
    for (const id of entry.supersedes.filter((id) => !entry.derived_from.includes(id))) {
      add(`supersedes-${id}`, <>{entry.status === "proposed" ? "Would supersede" : "Supersedes"} <Target id={id} lookup={lookup} /></>);
    }
  }
  if (entry.retracted_by_seq !== null) {
    add("retracted-by", <>Retracted by <Seq n={entry.retracted_by_seq} /><Who entry={lookup.bySeq.get(entry.retracted_by_seq)} /></>);
  }
  if (entry.answered_by_seqs.length > 0) {
    const [first, ...more] = entry.answered_by_seqs;
    add(
      "answered-by",
      <>
        Answered by <Seq n={first} />
        <Who entry={lookup.bySeq.get(first)} />
        {more.length > 0 && ` and ${more.length} more`}
      </>,
    );
  }
  if (entry.decided_by_seq !== null) {
    const verdict = lookup.bySeq.get(entry.decided_by_seq);
    add(
      "decided-by",
      <>
        {verdict?.status === "rejected" ? "Rejected" : verdict?.status === "accepted" ? "Accepted" : "Decided"} by{" "}
        <Seq n={entry.decided_by_seq} />
        <Who entry={verdict} />
      </>,
    );
  }
  const subject = entry.subject ? lookup.current.get(entry.subject) : undefined;
  if (subject?.accepted?.id === entry.id) {
    if (subject.pending) add("replaced-by", <><Seq n={subject.pending.seq} /> proposes to replace it</>);
    if (subject.kb_ref) add("kb", <>KB <em>{subject.kb_ref}</em></>);
  }
  if (entry.quarantined && !entry.retracted) {
    add("quarantined", <>Left out of digests and prompts while <em>{entry.provenance.machine ?? "its source"}</em> is quarantined</>);
    if (entry.quarantined_at) add("quarantine-note", <QuarantineNote facts={entry} />);
  }
  if (entry.refs.length > 0) {
    add(
      "refs",
      <>
        Refers to{" "}
        {entry.refs.map((id, i) => {
          const target = lookup.byId.get(id);
          return (
            <span key={id}>
              {i > 0 && ", "}
              {target ? <Seq n={target.seq} /> : <em>an earlier entry</em>}
            </span>
          );
        })}
      </>,
    );
  }

  return lines.length > 0 ? <div className="proj-le-links">{lines}</div> : null;
}
