import { useMutation } from "@tanstack/react-query";
import { useRef } from "react";
import { type CurrentItem, type LedgerEntry, ledgerApi } from "../../api/ledger";
import { quarantineSentence } from "../../ledger";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, FileIcon, LockIcon, XIcon } from "../icons";
import { Button, Tag } from "../ui";
import { writer } from "./ledgerView";
import { refusalText } from "./refusal";
import { useRefreshProjectLedger } from "./refresh";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";
import { QuarantineNote } from "../QuarantineNote";

/** "decision · accepted by you · 30 d ago · from #103": what an entry in force says about itself. */
function InForceMeta({ entry, origin }: { entry: LedgerEntry; origin: LedgerEntry | undefined }) {
  return (
    <span className="proj-cs-meta">
      {entry.type} · accepted by {writer(entry)} · <time dateTime={entry.provenance.time}>{ago(entry.provenance.time)} ago</time>
      {origin && ` · from #${origin.seq}`}
    </span>
  );
}

/**
 * One subject of the Current tab (the compacted ledger): the subject and its KB page, the entry in
 * force, and the proposal waiting to replace it with Accept / Reject. A subject with a proposal has
 * the signal on its edge; a settled one is green.
 */
export function CurrentSubject({
  slug,
  item,
  origin,
  writable,
}: {
  slug: string;
  item: CurrentItem;
  /** The proposal the entry in force was made from, when it is known. */
  origin: LedgerEntry | undefined;
  writable: boolean;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjectLedger();
  const accept = useRef<HTMLButtonElement>(null);
  const reject = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(accept);
  useKeepFocusWhenRemoved(reject);
  const { accepted, pending } = item;

  const decide = useMutation({
    // The verdict names the proposal that was on screen when it was pressed, not whatever holds the slot later.
    mutationFn: ({ verdict, entry }: { verdict: "accept" | "reject"; entry: LedgerEntry }) => ledgerApi[verdict](slug, entry.id),
    onSuccess: refresh,
    onError: () => void refresh(),
  });
  const size = phone ? "lg" : "sm";

  return (
    <li className="proj-cs" data-state={pending ? "pending" : "settled"} data-focus-home tabIndex={-1}>
      <div className="proj-cs-subject">
        <span className="proj-cs-name">{item.subject}</span>
        {item.kb_ref && (
          <span className="proj-cs-kb">
            <FileIcon />
            {item.kb_ref}
          </span>
        )}
      </div>
      <div className="proj-cs-col">
        <span className="proj-cs-kicker">In force</span>
        {accepted ? (
          <>
            <p className="proj-cs-text">
              <span className="proj-cs-seq">#{accepted.seq}</span>
              {accepted.summary}
            </p>
            <InForceMeta entry={accepted} origin={origin} />
          </>
        ) : (
          <>
            <p className="proj-cs-text">Nothing accepted yet</p>
            <span className="proj-cs-meta">{pending?.type} · new subject</span>
          </>
        )}
      </div>
      {pending && (
        <div className="proj-cs-col proj-cs-next">
          <span className="proj-cs-kicker">Proposed to replace it</span>
          <p className="proj-cs-text">
            <span className="proj-cs-seq">#{pending.seq}</span>
            {pending.summary}
          </p>
          <span className="proj-cs-meta">
            {writer(pending)} · <time dateTime={pending.provenance.time}>{ago(pending.provenance.time)} ago</time>
            {pending.confidence && ` · confidence ${pending.confidence}`}
          </span>
          {pending.quarantined && (
            <>
              <span className="proj-cs-flag">
                <Tag
                  tone="waiting"
                  icon={<LockIcon />}
                  title={quarantineSentence(pending) ?? "The proposing machine or session is quarantined"}
                >
                  Quarantined source
                </Tag>
              </span>
              <span className="proj-cs-meta">
                <QuarantineNote facts={pending} /> Its source is hidden from agents. Your verdict is recorded under your name, so read it before you decide.
              </span>
            </>
          )}
          {writable && (
            <span className="proj-cs-actions">
              <Button
                ref={reject}
                variant="danger"
                size={size}
                block={phone}
                icon={<XIcon />}
                aria-label={`Reject #${pending.seq}`}
                aria-disabled={decide.isPending || undefined}
                loading={decide.isPending && decide.variables?.verdict === "reject"}
                onClick={() => decide.mutate({ verdict: "reject", entry: pending })}
              >
                Reject
              </Button>
              <Button
                ref={accept}
                variant="primary"
                size={size}
                block={phone}
                icon={<CheckIcon />}
                aria-label={`Accept #${pending.seq}`}
                aria-disabled={decide.isPending || undefined}
                loading={decide.isPending && decide.variables?.verdict === "accept"}
                onClick={() => decide.mutate({ verdict: "accept", entry: pending })}
              >
                Accept
              </Button>
            </span>
          )}
        </div>
      )}
      {!pending && <p className="proj-cs-settled">No proposal waiting</p>}
      {/* Outside the proposal's column: a refusal re-reads the view, and the proposal it was about may be gone by then. */}
      {decide.error && decide.variables && (!pending || pending.id === decide.variables.entry.id) && (
        <p role="alert" className="proj-le-error proj-cs-error">
          {refusalText(decide.error, {
            already_decided: `#${decide.variables.entry.seq} was already decided. The list is up to date now.`,
            entry_retracted: `#${decide.variables.entry.seq} was retracted. The list is up to date now.`,
            project_archived: "This project is archived: its ledger is read-only.",
          })}
        </p>
      )}
    </li>
  );
}
