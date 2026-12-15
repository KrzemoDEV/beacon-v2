import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { chatApi, type Proposal } from "../api/chat";
import {
  chatKey,
  decisionNote,
  proposalState,
  relativeFuture,
  shortTime,
  waited,
} from "../chat";
import { useNow } from "../tasks";
import { useIsMobile } from "../useIsMobile";
import { PlayIcon, SendIcon } from "./chat/chatIcons";
import { ProposalFacts } from "./chat/ProposalFacts";
import {
  BoardIcon,
  CheckIcon,
  CheckSquareIcon,
  LockIcon,
  PauseIcon,
  XIcon,
} from "./icons";
import { Button, StatusPill, type PillTone, type Tone } from "./ui";

// A title a person reads first; the action's own name stays next to it, in mono.
const ACTION_TITLE: Record<string, string> = {
  create_task: "Create a task",
  assign_task: "Assign a task to a session",
  answer_permission: "Let a session use a tool",
  ack_session: "Acknowledge a session's alert",
  send_to_session: "Send a message to a session",
  start_session: "Start a session",
  stop_session: "Stop a session",
};

/** The title a person reads for an action ("Stop a session"); an action without one keeps its name. */
export function actionTitle(action: string): string {
  return ACTION_TITLE[action] ?? action;
}

const ACTION_ICON: Record<string, ReactNode> = {
  create_task: <CheckSquareIcon />,
  assign_task: <BoardIcon />,
  answer_permission: <LockIcon />,
  ack_session: <CheckIcon />,
  send_to_session: <SendIcon />,
  start_session: <PlayIcon />,
  stop_session: <XIcon />,
};

// A status is a lamp and a word (never the colour alone); the rail of the card has the same hue.
const STATE: Record<string, { tone: PillTone; hue: Tone; word: string; explain: string }> = {
  pending: {
    tone: "accent",
    hue: "accent",
    word: "waiting for you",
    explain:
      "Nothing runs until you approve. A second click, or another tab, gets an error " +
      "instead of running it twice.",
  },
  approved: { tone: "working", hue: "working", word: "approved, running", explain: "Approved; it is running now." },
  executed: { tone: "done", hue: "done", word: "executed", explain: "Approved by you and done." },
  rejected: { tone: "idle", hue: "idle", word: "rejected", explain: "Rejected; nothing ran." },
  denied: {
    tone: "error",
    hue: "error",
    word: "denied by policy",
    explain: "The policy for this action is deny: nothing ran, and the model was told not to retry.",
  },
  failed: { tone: "error", hue: "error", word: "failed", explain: "It did not complete." },
  expired: { tone: "stale", hue: "idle", word: "expired", explain: "Nobody decided in time, so nothing ran." },
};

/** "by you", "by the system": who decided, as the server records it. */
function by(kind: string | null): string {
  if (kind === "human") return " by you";
  if (kind === "system") return " by the system";
  return "";
}

function Moment({ at, children }: { at: string; children?: ReactNode }) {
  return <time dateTime={at}>{children ?? shortTime(at)}</time>;
}

/** The line at the foot of a card: when it expires, or what became of it and under which policy. */
function FootLine({ proposal, state, now }: { proposal: Proposal; state: string; now: number }) {
  if (state === "pending") {
    return (
      <>
        Expires {relativeFuture(proposal.expires_at, now)} · <Moment at={proposal.expires_at} />
      </>
    );
  }
  if (state === "expired") {
    return (
      <>
        Expired <Moment at={proposal.expires_at} /> · it waited{" "}
        {waited(proposal.created_at, proposal.expires_at)}
      </>
    );
  }
  const at = proposal.decided_at ?? proposal.executed_at;
  if (!at) return null;
  const verb = state === "denied" ? "Refused" : proposal.decided_by_kind === "policy" ? "Ran" : "Decided";
  return (
    <>
      {verb} <Moment at={at} />
      {by(proposal.decided_by_kind)} · policy {proposal.policy}
    </>
  );
}

/**
 * One action the model asked for (ADR-034): what it would do, under which policy, and, while it
 * waits, Approve (the one yellow button) and Reject. Nothing here runs anything by itself: the
 * server's atomic claim decides, so a second click, or another tab, gets a 409. The card then
 * reads the proposal again and says in one line that it lost the race.
 *
 * On a phone a decided card is folded to its title, status and one line; tapping the title opens it.
 */
export function ProposalCard({ proposal }: { proposal: Proposal }) {
  const queryClient = useQueryClient();
  const titleId = useId();
  const factsId = useId();
  const mobile = useIsMobile();
  const now = useNow(30_000);
  const [opened, setOpened] = useState(false);
  const card = useRef<HTMLElement>(null);
  const decide = useMutation({
    mutationFn: (approve: boolean) =>
      approve ? chatApi.approve(proposal.proposal_id) : chatApi.reject(proposal.proposal_id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: chatKey }),
  });
  const state = proposalState(proposal, now);
  const pending = state === "pending";

  // When the card is decided its buttons go: if the focus was on them (it falls to the page), it
  // moves to the card, where the new status and the note are.
  const wasPending = useRef(pending);
  useEffect(() => {
    if (wasPending.current && !pending && document.activeElement === document.body) card.current?.focus();
    wasPending.current = pending;
  }, [pending]);

  const view = STATE[state] ?? { tone: "idle" as const, hue: "idle" as const, word: state, explain: "" };
  // A note about a lost race belongs to the card the person is looking at: it is not folded away.
  const folded = mobile && !pending && !opened && !decide.error;
  const title = actionTitle(proposal.action);
  const explain =
    state === "executed" && proposal.decided_by_kind === "policy"
      ? "Ran by itself: the policy for this action is auto."
      : view.explain;
  const note = decide.error ? decisionNote(decide.error) : null;
  const foot = <FootLine proposal={proposal} state={state} now={now} />;

  return (
    <article
      className="chat-card ui-hue"
      data-tone={view.hue}
      data-state={state}
      data-folded={folded || undefined}
      data-phone={mobile || undefined}
      data-pending={pending || undefined}
      aria-labelledby={titleId}
      tabIndex={-1}
      ref={card}
    >
      <header className="chat-card-head">
        <span className="chat-card-icon" aria-hidden="true">
          {ACTION_ICON[proposal.action] ?? <PauseIcon />}
        </span>
        <div className="chat-card-title">
          <h3 id={titleId}>
            {mobile && !pending ? (
              // The whole folded card is the target of this button (see chat.css).
              <button
                type="button"
                className="chat-card-toggle"
                aria-expanded={!folded}
                aria-controls={folded ? undefined : factsId}
                onClick={() => setOpened(!opened)}
              >
                {title}
              </button>
            ) : (
              title
            )}
          </h3>
          <span className="chat-card-action">{proposal.action}</span>
        </div>
        <span className="chat-card-pill">
          <StatusPill tone={view.tone} label={view.word} />
        </span>
      </header>
      {folded ? (
        <p className="chat-card-line">
          {proposal.error && state === "failed" ? proposal.error : foot}
        </p>
      ) : (
        <div id={factsId} className="chat-card-body">
          {explain && <p className="chat-card-explain">{explain}</p>}
          <ProposalFacts proposal={proposal} />
          {/* The stored refusal is not announced: it is part of the card, and a conversation with
              several failed cards would read them all out on opening. */}
          {proposal.error && (
            <p className="chat-card-error">
              <b>Error</b> {proposal.error}
            </p>
          )}
          {note && (
            <p className="chat-card-note" role="status">
              {note}
            </p>
          )}
          {decide.error && !note && (
            <p className="chat-card-error" role="alert">
              {decide.error.message}
            </p>
          )}
          <footer className="chat-card-foot">
            {pending && (
              <div className="chat-card-actions">
                {/* aria-disabled, not disabled: the focus stays on the button while the decision is on
                    its way. When the card is decided the buttons go and the focus moves to the card. */}
                <Button
                  variant="primary"
                  size={mobile ? "lg" : "md"}
                  icon={<CheckIcon />}
                  loading={decide.isPending && decide.variables === true}
                  aria-disabled={decide.isPending || undefined}
                  onClick={() => decide.mutate(true)}
                >
                  Approve
                </Button>
                <Button
                  size={mobile ? "lg" : "md"}
                  icon={<XIcon />}
                  loading={decide.isPending && decide.variables === false}
                  aria-disabled={decide.isPending || undefined}
                  onClick={() => decide.mutate(false)}
                >
                  Reject
                </Button>
              </div>
            )}
            <span className="chat-card-time">{foot}</span>
          </footer>
        </div>
      )}
    </article>
  );
}
