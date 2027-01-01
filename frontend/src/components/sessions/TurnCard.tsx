import { useId, useState } from "react";
import type { SessionDetail } from "../../api/client";
import { describeEvent, describeStep, type Turn } from "../../eventText";
import { CheckIcon, ChevronDownIcon } from "../icons";
import { SummaryBlock } from "../tldr/SummaryBlock";
import { StatusPill, type StatusTone } from "../ui";
import { EventContent } from "./EventContent";
import { PersonIcon } from "./icons";
import { StepRow, clock } from "./StepRow";

type Outcome = { tone: StatusTone | "stale"; label: string };

/**
 * How a turn ended, as a pill. A turn with an answer finished. The newest turn without one is
 * still the session's current work, so it says what the session says; an older one that never got
 * an answer was cut off (or the session was closed).
 */
function outcomeOf(turn: Turn, newest: boolean, session: Pick<SessionDetail, "status" | "stale">): Outcome {
  if (turn.answer) return { tone: "done", label: "finished" };
  if (!newest) return { tone: "idle", label: "no answer" };
  if (session.stale) return { tone: "stale", label: "stale" };
  if (session.status === "done") return { tone: "done", label: "ended" };
  return { tone: session.status, label: session.status };
}

/**
 * One turn of the session: the prompt that opened it, how many steps it took and how it ended,
 * and (opened) the steps on their rail and the answer on a green panel. The head is a button: the
 * newest turn starts open, older ones start open on a desktop and closed on a phone, and any can
 * be toggled. A turn whose prompt is not loaded yet (a very long one) says so instead of a prompt.
 */
export function TurnCard({
  turn,
  newest,
  session,
  startsOpen,
  narrow,
}: {
  turn: Turn;
  /** The session's current turn. */
  newest: boolean;
  session: Pick<SessionDetail, "status" | "stale" | "cwd">;
  startsOpen: boolean;
  narrow: boolean;
}) {
  const [open, setOpen] = useState(startsOpen);
  const bodyId = useId();
  const outcome = outcomeOf(turn, newest, session);
  const prompt = turn.prompt
    ? describeEvent(
        { hook_event_name: "UserPromptSubmit", status: "working", message: turn.prompt.message },
        { cwd: session.cwd },
      )
    : null;
  const answer = turn.answer ? describeStep(turn.answer, { cwd: session.cwd }) : null;
  const label = turn.number === null ? "Earlier steps" : `Turn ${turn.number}`;
  const steps = turn.steps.length;

  return (
    <div className="sess-turn" data-open={open || undefined}>
      <h3 className="sess-turn-head">
        <button type="button" className="sess-turn-toggle" aria-expanded={open} aria-controls={bodyId} onClick={() => setOpen(!open)}>
          <span className="sess-turn-icon" aria-hidden="true">
            <PersonIcon />
          </span>
          <span className="sess-turn-text">
            <span className="sess-turn-kicker">
              {label}
              {newest && !turn.answer && " · now"}
              {turn.prompt && <time dateTime={turn.prompt.received_at}>{clock(turn.prompt.received_at, false)}</time>}
            </span>
            {prompt && <span className="sess-turn-prompt">{prompt.summary || "(empty prompt)"}</span>}
          </span>
          <span className="sess-turn-end">
            <span className="sess-turn-steps">
              {steps} {steps === 1 ? "step" : "steps"}
            </span>
            <StatusPill tone={outcome.tone} label={outcome.label} />
            <span className="sess-turn-chevron" aria-hidden="true">
              <ChevronDownIcon />
            </span>
          </span>
        </button>
      </h3>
      <div id={bodyId} className="sess-turn-body" hidden={!open}>
        {steps > 0 && (
          <ol className="sess-steps" aria-label={`Steps of ${label.toLowerCase()}`}>
            {turn.steps.map((step) => (
              <StepRow key={step.event_id} step={step} cwd={session.cwd} narrow={narrow} />
            ))}
          </ol>
        )}
        {turn.answer && answer && (
          <div className="sess-answer">
            <div className="sess-answer-head">
              <span className="sess-answer-kind">
                <CheckIcon />
                Finished
              </span>
              <time dateTime={turn.answer.received_at}>{clock(turn.answer.received_at)}</time>
            </div>
            <SummaryBlock
              kind="session_answer"
              source={turn.answer.event_id}
              chars={turn.answer.message?.length ?? 0}
              place="inset"
              level={4}
              title="Summary of the answer"
              actionName={`Summarize the answer of ${label.toLowerCase()}`}
            />
            <EventContent description={answer.description} error={answer.error} />
          </div>
        )}
        {steps === 0 && !turn.answer && <p className="sess-turn-empty">No step yet.</p>}
      </div>
    </div>
  );
}
