import { describeStep, type EventStep, type StepState } from "../../eventText";
import { EventContent } from "./EventContent";

/** HH:MM:SS in the browser's time zone (HH:MM for a narrow column); the full date is in the tooltip. */
export function clock(iso: string, seconds = true): string {
  return new Date(iso).toLocaleTimeString([], {
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
    ...(seconds ? { second: "2-digit" } : {}),
  });
}

// What each lamp on the rail means, in words for a screen reader (the colour is for the eyes).
const STATE_WORDS: Record<StepState | "info", string> = {
  running: "running",
  done: "done",
  failed: "failed",
  waiting: "waiting",
  info: "noted",
};

/**
 * One step of a turn: when, a lamp on the rail (done green, running blue, waiting amber, failed
 * red), the tool and what it did. A tool call's Pre and Post hooks are one step. Under it, what
 * the tool reported (`result`, a clipped summary the reporter sends when its machine allows it)
 * or, for a call on hold, why it waits. The session wrote all of it: it is shown as text.
 */
export function StepRow({
  step,
  cwd,
  narrow = false,
}: {
  step: EventStep;
  cwd: string | null;
  /** The phone's narrow time column. */
  narrow?: boolean;
}) {
  const { description, error } = describeStep(step, { cwd });
  // The session starting or ending is a note on the rail, not a tool that ran.
  const tone = step.state === "done" && (description.kind === "start" || description.kind === "end") ? "info" : step.state;
  const waitingOnPermission = step.state === "waiting" && step.hook_event_name === "PreToolUse";
  const result = error === null ? step.result?.trim() : null;
  return (
    <li className="sess-step" data-tone={tone}>
      <time className="sess-step-time" dateTime={step.received_at} title={new Date(step.received_at).toLocaleString()}>
        {clock(step.received_at, !narrow)}
      </time>
      <span className="sess-step-rail" aria-hidden="true">
        <i />
      </span>
      <div className="sess-step-body">
        <span className="visually-hidden">State: {STATE_WORDS[tone]}. </span>
        <div className="sess-step-line">
          <span className="sess-step-tool" title={step.hook_event_name ?? undefined}>
            {description.label}
          </span>
          <EventContent description={description} error={error} />
        </div>
        {waitingOnPermission && (
          <p className="sess-step-detail">Asked for permission · nothing runs until it is answered</p>
        )}
        {result && (
          <p className="sess-step-detail" title={result}>
            {result}
          </p>
        )}
      </div>
    </li>
  );
}
