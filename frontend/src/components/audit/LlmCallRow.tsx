import type { Ref } from "react";
import { Link, type To } from "react-router";
import type { LlmCall } from "../../api/llm";
import { formatCallTime, formatClock, formatCost, formatTokens, tokensSpoken, tokensTitle } from "../../llmFormat";
import { ago } from "../../sessions";
import { formatShortDate } from "./auditFormat";
import { Lamp, type Tone } from "../ui";
import { DurationBar } from "./DurationBar";

const STATUS_TONE: Record<LlmCall["status"], Tone> = { ok: "done", error: "error", unknown: "idle" };

/** A value the server did not record: a muted dash, never the word "null". */
function Unrecorded() {
  return (
    <span className="audit-call-none" title="Not recorded">
      —
    </span>
  );
}

/**
 * One traced call, a link that opens it (`to`: the same page with `?call=`). `layout="row"` is the
 * desktop line (status, time, model with caller and route under it, tokens in and out with the
 * finish reason, the cost, the duration bar); `"card"` the phone's: model, cost and time over
 * status, tokens and the bar. `selected` marks the call that is open beside the list.
 *
 * Everything on it came from a client of the model proxy or a model: it is text, nothing else.
 */
export function LlmCallRow({
  call,
  to,
  layout,
  selected,
  now,
  linkRef,
}: {
  call: LlmCall;
  to: To;
  layout: "row" | "card";
  selected: boolean;
  /** Epoch milliseconds: a call of another day shows its date above the clock. */
  now: number;
  linkRef?: Ref<HTMLAnchorElement>;
}) {
  const row = layout === "row";
  const tokens = formatTokens(call);
  const cost = formatCost(call.cost_usd);
  const started = new Date(call.started_at);
  const sameDay = started.toDateString() === new Date(now).toDateString();
  const where = [call.endpoint === "openrouter" ? "OpenRouter" : null, call.caller, call.route]
    .filter(Boolean)
    .join(" · ");
  const finish = call.finish_reason ?? (call.status === "unknown" ? "not recorded" : "no finish");

  return (
    <li className="audit-call-item">
      <Link
        ref={linkRef}
        to={to}
        // The opened call is beside the list: its panel takes the focus (LlmCallPanel).
        state={{ focusPanel: true }}
        className="audit-call ui-hue"
        data-layout={layout}
        data-status={call.status}
        data-tone={STATUS_TONE[call.status]}
        data-selected={selected || undefined}
        aria-current={selected ? "true" : undefined}
      >
        <span className="audit-call-status">
          <Lamp tone={STATUS_TONE[call.status]} />
          {call.status}
        </span>
        <time className="audit-call-time" dateTime={call.started_at} title={formatCallTime(call.started_at)}>
          {row ? (
            <>
              {!sameDay && <span className="audit-call-day">{formatShortDate(call.started_at, new Date(now))}</span>}
              {formatClock(call.started_at)}
            </>
          ) : (
            // A card is narrow: "3 min" rather than a clock (the clock is in the tooltip).
            ago(call.started_at, now)
          )}
        </time>
        <span className="audit-call-model">
          <span className="audit-call-name" data-unknown={call.model === null || undefined}>
            {call.model ?? "unknown model"}
          </span>
          <span className="audit-call-where">{where || "—"}</span>
        </span>
        <span className="audit-call-tokens" title={tokensTitle(call)}>
          {tokens === null ? (
            <Unrecorded />
          ) : (
            <>
              <span aria-hidden="true">{tokens}</span>
              <span className="visually-hidden">{tokensSpoken(call)}</span>
            </>
          )}
          <span className="audit-call-finish">{finish}</span>
        </span>
        <span className="audit-call-cost">{cost ?? <Unrecorded />}</span>
        <DurationBar call={call} />
      </Link>
    </li>
  );
}
