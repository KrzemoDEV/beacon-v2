import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../../api/client";
import { type ReviewItem, ledgerApi } from "../../api/ledger";
import { authorLabel, bodyText, quarantineSentence } from "../../ledger";
import { adrName, confidenceTone } from "../../reviewQueue";
import { ago } from "../../sessions";
import { charsOf } from "../../tldr";
import { CheckIcon, FileIcon, LockIcon, PlusIcon, XIcon } from "../icons";
import { LedgerTypeTag } from "../project/LedgerTypeTag";
import { useRefreshProjectLedger } from "../project/refresh";
import { failureSentence } from "../shell/failure";
import { Button, Callout, FactList, FactRow, Lamp, ResponsiveOverlay, Tag, TextField } from "../ui";
import { QuarantineNote } from "../QuarantineNote";
import { SummaryBlock } from "../tldr/SummaryBlock";
import { AdrPreview } from "./AdrPreview";
import { Why } from "./Why";

export type Verdict = "accept" | "reject";

/** What the queue needs to know when a card's proposal leaves it. */
export type Decided =
  | { kind: "verdict"; verdict: Verdict; item: ReviewItem }
  | { kind: "gone"; reason: "decided" | "retracted"; item: ReviewItem };

const REASON_MAX = 500;

/**
 * One proposal waiting for a decision. Accept is the card's one yellow action; Reject is quiet
 * red (it appends a rejection and the subject keeps what is in force, nothing is lost). A reason
 * is optional and kept with the verdict. A refusal because someone decided it first (409
 * `already_decided`, `entry_retracted`) is not an error of this card: the queue is read again
 * and told, and the card goes. Any other refusal stays on the card.
 */
export function ReviewCard({
  item,
  showProject,
  phone,
  onDecided,
}: {
  item: ReviewItem;
  showProject: boolean;
  phone: boolean;
  onDecided: (decided: Decided) => void;
}) {
  // The ledger, the audit log and the projects: their "N to review" counts change with a verdict.
  const refresh = useRefreshProjectLedger();
  const { proposal, accepted } = item;
  const [reason, setReason] = useState("");
  const [reasonOpen, setReasonOpen] = useState(false);
  const titleId = useId();

  const decide = useMutation({
    mutationFn: (verdict: Verdict) => ledgerApi[verdict](item.project, proposal.id, reason.trim() || undefined),
    onSuccess: async (_entry, verdict) => {
      // Told before the lists are read: the card goes with them, and the queue must know where
      // the focus goes next.
      onDecided({ kind: "verdict", verdict, item });
      await refresh();
    },
    onError: async (error) => {
      if (error instanceof ApiError && (error.code === "already_decided" || error.code === "entry_retracted")) {
        onDecided({ kind: "gone", reason: error.code === "entry_retracted" ? "retracted" : "decided", item });
        await refresh();
      }
    },
  });

  const body = bodyText(proposal);
  const tone = confidenceTone(proposal.confidence);
  const size = phone ? "lg" : "md";
  const pending = decide.isPending;
  // The refusals that have a page-level notice are not repeated on the card.
  const cardError =
    decide.error && !(decide.error instanceof ApiError && (decide.error.code === "already_decided" || decide.error.code === "entry_retracted"))
      ? decide.error
      : null;

  return (
    <li className="rq-card" data-rq-card tabIndex={-1} aria-labelledby={titleId}>
      <div className="rq-head">
        <p className="rq-subject">
          <span className="rq-subject-name">{item.subject}</span>
          {proposal.quarantined && (
            <Tag
              tone="waiting"
              icon={<LockIcon />}
              title={quarantineSentence(proposal) ?? "The proposing machine or session is quarantined"}
            >
              Quarantined source
            </Tag>
          )}
        </p>
        <span className="rq-seq">#{proposal.seq}</span>
      </div>

      <div className="rq-body">
        <h3 id={titleId} className="rq-title">
          {proposal.summary}
        </h3>
        {!proposal.quarantined && proposal.visibility === "shared" && (
          <SummaryBlock
            kind="ledger_entry"
            source={`${item.project}/${proposal.id}`}
            chars={charsOf(proposal.summary, body)}
            place="card"
            level={4}
            actionName={`Summarize ${item.subject}`}
          />
        )}
        {body ? <Why text={body} phone={phone} /> : <p className="rq-nothing">The author gave no reasons.</p>}
        {proposal.quarantined && (
          <p className="rq-quarantine">
            <QuarantineNote facts={proposal} /> Its source is hidden from agents. Your verdict is recorded under
            your name, so read the text before you accept.
          </p>
        )}
      </div>

      <FactList className="rq-facts" labelWidth={phone ? 110 : 96}>
        {showProject && (
          <FactRow
            label="Project"
            mono
            value={<Link to={`/projects/${encodeURIComponent(item.project)}?tab=ledger`}>{item.project}</Link>}
          />
        )}
        <FactRow label="Type" value={<LedgerTypeTag type={proposal.type} />} />
        <FactRow
          label="Proposed by"
          value={
            <>
              <bdi>{authorLabel(proposal)}</bdi> · <time dateTime={proposal.provenance.time}>{ago(proposal.provenance.time)}</time> ago
            </>
          }
        />
        {proposal.provenance.model && <FactRow label="Model" mono value={<bdi>{proposal.provenance.model}</bdi>} />}
        {proposal.confidence && (
          <FactRow
            label="Confidence"
            value={
              <span className="rq-confidence">
                {tone && <Lamp tone={tone} />}
                {proposal.confidence}
              </span>
            }
          />
        )}
        <FactRow
          label="Replaces"
          value={
            accepted ? (
              <>
                #{accepted.seq} {accepted.summary}
                {item.kb_ref && <span className="rq-adr-ref"> · {adrName(item.kb_ref)}</span>}
              </>
            ) : (
              "nothing: a new subject"
            )
          }
        />
      </FactList>

      <div className="rq-actions">
        {(!phone || reasonOpen) && (
          <div className="rq-reason">
            <TextField
              label={`Reason for ${item.subject}`}
              hideLabel
              placeholder="Reason (optional), kept with the verdict"
              value={reason}
              maxLength={REASON_MAX}
              onChange={setReason}
            />
          </div>
        )}
        {phone && !reasonOpen && (
          <Button variant="ghost" size="lg" icon={<PlusIcon />} className="rq-add-reason" onClick={() => setReasonOpen(true)}>
            Add a reason
          </Button>
        )}
        <Button
          variant="primary"
          size={size}
          icon={<CheckIcon />}
          aria-label={`Accept ${item.subject}`}
          loading={pending && decide.variables === "accept"}
          aria-disabled={(pending && decide.variables !== "accept") || undefined}
          onClick={() => decide.mutate("accept")}
        >
          Accept
        </Button>
        <ResponsiveOverlay
          title={`Reject #${proposal.seq}?`}
          width={380}
          trigger={(props) => (
            <Button
              {...props}
              variant="danger"
              size={size}
              icon={<XIcon />}
              aria-label={`Reject ${item.subject}`}
              aria-disabled={(pending && decide.variables !== "reject") || undefined}
            >
              Reject
            </Button>
          )}
          footer={({ close }) => (
            <div className="rq-preview-actions">
              <Button variant="ghost" size={size} block={phone} onClick={close}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                size={size}
                block={phone}
                icon={<XIcon />}
                loading={pending && decide.variables === "reject"}
                onClick={() => decide.mutate("reject")}
              >
                Reject
              </Button>
            </div>
          )}
        >
          {() => (
            <div className="rq-confirm">
              <p>The proposal is not added to the ledger. The session can propose it again.</p>
              <p className="rq-confirm-reason">
                {reason.trim() ? `Your reason: ${reason.trim()}` : "No reason given. A reason typed in the card is kept with the rejection."}
              </p>
              {cardError && decide.variables === "reject" && <p className="rq-error">{failureSentence(cardError)}</p>}
            </div>
          )}
        </ResponsiveOverlay>
        {item.adr_preview_available && (
          <ResponsiveOverlay
            title={`ADR page preview · #${proposal.seq}`}
            hint="Esc closes"
            width={520}
            trigger={(props) => (
              <Button
                {...props}
                variant="ghost"
                size={size}
                className="rq-preview"
                icon={<FileIcon />}
                aria-label={`Preview the ADR page for ${item.subject}`}
              >
                Preview ADR page
              </Button>
            )}
            footer={({ close }) => (
              <div className="rq-preview-actions">
                {!phone && (
                  <Button variant="ghost" onClick={close}>
                    Close
                  </Button>
                )}
                <Button
                  variant="primary"
                  size={size}
                  block={phone}
                  icon={<CheckIcon />}
                  loading={pending && decide.variables === "accept"}
                  aria-disabled={(pending && decide.variables !== "accept") || undefined}
                  onClick={() => decide.mutate("accept")}
                >
                  Accept #{proposal.seq}
                </Button>
              </div>
            )}
          >
            {() => <AdrPreview project={item.project} seq={proposal.seq} />}
          </ResponsiveOverlay>
        )}
      </div>

      {cardError && (
        <Callout tone="error" alert title={`Could not ${decide.variables ?? "decide"} #${proposal.seq}`}>
          {failureSentence(cardError)}
        </Callout>
      )}
    </li>
  );
}
