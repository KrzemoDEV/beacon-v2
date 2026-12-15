import type { LlmCall } from "../../api/llm";
import { durationFraction, durationPace, formatDuration } from "../../llmFormat";

/**
 * A call's duration: a bar on a log scale (50 ms to 30 s), amber over 10 s, red for an error,
 * and the value in words. The bar is only a picture of the value next to it, so it is hidden
 * from a screen reader; a call without a duration has no bar and a dash.
 */
export function DurationBar({ call }: { call: Pick<LlmCall, "status" | "duration_ms"> }) {
  const pace = durationPace(call);
  const text = formatDuration(call.duration_ms);
  return (
    <span className="audit-duration">
      <span className="audit-duration-track" data-pace={pace} aria-hidden="true">
        <span
          className="audit-duration-fill"
          style={{ width: `${(durationFraction(call.duration_ms) * 100).toFixed(1)}%` }}
        />
      </span>
      {text === null ? (
        <span className="audit-duration-value" title="Not recorded">
          —
        </span>
      ) : (
        <span className="audit-duration-value">{text}</span>
      )}
    </span>
  );
}
