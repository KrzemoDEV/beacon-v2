import type { LlmModelDuration } from "../../api/llm";
import { shortModelName } from "../../llmFormat";

// The chart's tallest bar, in px; every other bar is in proportion, with a sliver for the
// quick ones so that a model with a bar is never mistaken for a model with none.
const TALLEST = 44;
const SHORTEST = 3;
// The widest label, in characters, before a name is shortened (the label's column at 11 px mono).
const LABEL_CHARS = 10;
// A tile has room for this many models; the rest are in Phoenix.
const MODELS = 4;

const seconds = (ms: number) => (ms / 1000).toFixed(1);

function name(model: LlmModelDuration): string {
  return model.model ?? "unknown";
}

/** The picture's text alternative: every number in one sentence. */
function describe(models: readonly LlmModelDuration[], period: string): string {
  const parts = models.map((model) => {
    const p50 = model.p50_ms === null ? "no value" : seconds(model.p50_ms);
    const p95 = model.p95_ms === null ? "no value" : seconds(model.p95_ms);
    return `${name(model)} ${p50} and ${p95}`;
  });
  return `Duration by model ${period}, seconds, p50 and p95: ${parts.join(", ")}`;
}

/**
 * p50 and p95 duration of the busiest models, as pairs of bars in seconds. It is a picture, so
 * it is one `img` with the numbers in its label; the legend under it says which bar is which.
 * `period` completes the sentence ("in the last 24 hours").
 */
export function ModelDurationChart({
  models,
  period,
}: {
  models: readonly LlmModelDuration[];
  period: string;
}) {
  const shown = [...models].sort((a, b) => b.calls - a.calls).slice(0, MODELS);
  const slowest = Math.max(1, ...shown.flatMap((model) => [model.p50_ms ?? 0, model.p95_ms ?? 0]));
  const height = (ms: number | null) =>
    ms === null ? SHORTEST : Math.max(SHORTEST, Math.round((ms / slowest) * TALLEST));

  if (shown.length === 0) return null;
  return (
    <div className="audit-chart">
      <div className="audit-chart-bars" role="img" aria-label={describe(shown, period)}>
        {shown.map((model) => (
          <div key={model.model ?? "unknown"} className="audit-chart-group">
            <div className="audit-chart-pair">
              <span className="audit-chart-bar" data-pct="50">
                <span className="audit-chart-value">{model.p50_ms === null ? "—" : seconds(model.p50_ms)}</span>
                <span className="audit-chart-column" style={{ height: height(model.p50_ms) }} />
              </span>
              <span className="audit-chart-bar" data-pct="95">
                <span className="audit-chart-value">{model.p95_ms === null ? "—" : seconds(model.p95_ms)}</span>
                <span className="audit-chart-column" style={{ height: height(model.p95_ms) }} />
              </span>
            </div>
            <span className="audit-chart-label" title={name(model)}>
              {shortModelName(name(model), LABEL_CHARS)}
            </span>
          </div>
        ))}
      </div>
      <p className="audit-chart-legend" aria-hidden="true">
        <span data-pct="50">p50</span>
        <span data-pct="95">p95 · seconds</span>
      </p>
    </div>
  );
}
