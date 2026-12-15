import { Link, type To } from "react-router";
import type { LlmStatus, LlmSummary, LlmWindow } from "../../api/llm";
import { ModelDurationChart } from "../../components/audit/ModelDurationChart";
import { AlertIcon, ClockIcon, DatabaseIcon, GlobeIcon, PlugIcon, SignalIcon } from "../../components/icons";
import { PageError } from "../../components/shell";
import { KpiTile, Lamp, LinkButton, Skeleton, StackedBar } from "../../components/ui";
import { LLM_WINDOWS, useLlmSummary } from "../../llm";
import { formatCompact, formatDuration, formatPercent, webHref } from "../../llmFormat";
import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";

const count = new Intl.NumberFormat("en-GB");

/**
 * The five tiles above the calls: totals over every call of the chosen window, read by the server
 * (not the ones loaded below). Numbers the server could only partly count say so.
 */
export function LlmSummaryTiles({
  range,
  status,
  callTo,
}: {
  range: LlmWindow;
  status: LlmStatus;
  /** Where "largest call" goes: the page with that call open. */
  callTo: (spanId: string) => To;
}) {
  const summary = useLlmSummary(range);
  const when = LLM_WINDOWS.find((option) => option.value === range) ?? LLM_WINDOWS[1];

  if (summary.isPending) {
    return (
      <Skeleton kind="tile" count={5} className="audit-kpis" label="Loading the call totals" />
    );
  }
  if (summary.isError) {
    return (
      <PageError
        tone="waiting"
        title="Could not load the totals"
        error={summary.error}
        onRetry={() => void summary.refetch()}
      >
        The calls below are not affected.
      </PageError>
    );
  }

  return (
    <>
      <div className="audit-kpis">
        <CallsTile summary={summary.data} unit={when.unit} />
        <ErrorsTile summary={summary.data} unit={when.unit} />
        <TokensTile summary={summary.data} unit={when.unit} callTo={callTo} />
        <div data-wide>
          <DurationTile summary={summary.data} period={when.phrase} />
        </div>
        <TracingTile status={status} />
      </div>
      {/* The server reads at most so many spans per window; past that the numbers are a lower bound. */}
      {!summary.data.complete && (
        <p className="audit-partial">
          <AlertIcon />
          These numbers are partial: Beacon read only the newest calls of this window, so the real
          totals are higher.
        </p>
      )}
    </>
  );
}

type TileProps = { summary: LlmSummary; unit: string };

function CallsTile({ summary, unit }: TileProps) {
  const { calls } = summary;
  return (
    <KpiTile
      tone="neutral"
      label="Calls"
      value={count.format(calls.total)}
      unit={unit}
      icon={<SignalIcon />}
      meta={
        <div className="audit-kpi-block">
          <StackedBar
            label="Calls by status"
            segments={[
              { label: "ok", count: calls.ok, tone: "done" },
              { label: "error", count: calls.error, tone: "error" },
              { label: "unknown", count: calls.unknown, tone: "idle" },
            ]}
          />
          {/* The count comes first and sits beside its word, as in the frame (a LegendRow right-aligns it). */}
          <ul className="audit-legend">
            {(
              [
                ["done", calls.ok, "ok"],
                ["error", calls.error, "error"],
                ["idle", calls.unknown, "unknown"],
              ] as const
            ).map(([tone, n, word]) => (
              <li key={word}>
                <Lamp tone={tone} />
                <b>{count.format(n)}</b> {word}
              </li>
            ))}
          </ul>
        </div>
      }
    />
  );
}

function ErrorsTile({ summary, unit }: TileProps) {
  const { calls } = summary;
  const rate = formatPercent(calls.error, calls.total);
  // The models that failed most, worst first.
  const worst = [...summary.errors_by_model]
    .filter((model) => model.errors > 0)
    .sort((a, b) => b.errors - a.errors)
    .slice(0, 2);
  return (
    <KpiTile
      tone="error"
      label="Errors"
      value={rate ?? "—"}
      unit={rate === null ? undefined : `% ${unit}`}
      icon={<AlertIcon />}
      meta={
        <>
          <span className="audit-mini">
            {rate === null ? (
              "No calls in this window"
            ) : calls.error === 0 ? (
              <>
                None of <b>{count.format(calls.total)}</b> calls failed
              </>
            ) : (
              <>
                <b>{count.format(calls.error)}</b> of {count.format(calls.total)} calls failed
              </>
            )}
          </span>
          {worst.map((model) => (
            <span key={model.model ?? "unknown"} className="audit-mini">
              {model.model ?? "unknown model"} <b>{count.format(model.errors)}</b>
            </span>
          ))}
        </>
      }
    />
  );
}

function TokensTile({ summary, unit, callTo }: TileProps & { callTo: (spanId: string) => To }) {
  const { tokens } = summary;
  return (
    <KpiTile
      tone="neutral"
      label="Tokens"
      value={formatCompact(tokens.total)}
      unit={unit}
      icon={<DatabaseIcon />}
      meta={
        <>
          <span className="audit-mini">
            in <b>{formatCompact(tokens.prompt)}</b> · out <b>{formatCompact(tokens.completion)}</b>
          </span>
          {tokens.largest && (
            <span className="audit-mini">
              {/* The biggest call is one tap away: a cost question starts there. */}
              <Link to={callTo(tokens.largest.span_id)} state={{ focusPanel: true }}>
                largest call
              </Link>{" "}
              <b>{formatCompact(tokens.largest.total_tokens)}</b>
            </span>
          )}
          {tokens.calls_without_counts > 0 && (
            <span className="audit-mini">
              {count.format(tokens.calls_without_counts)} without counts
            </span>
          )}
        </>
      }
    />
  );
}

function DurationTile({ summary, period }: { summary: LlmSummary; period: string }) {
  const { duration } = summary;
  return (
    <KpiTile
      tone="neutral"
      label="Duration by model"
      value={formatDuration(duration.p50_ms) ?? "—"}
      unit={`p50 · p95 ${formatDuration(duration.p95_ms) ?? "—"}`}
      icon={<ClockIcon />}
      meta={<ModelDurationChart models={duration.by_model} period={period} />}
    />
  );
}

/** Whether Phoenix answered, with when that was and a way into it. Only shown while it did. */
function TracingTile({ status }: { status: LlmStatus }) {
  const now = useNow(5_000);
  const phone = useIsMobile();
  const href = webHref(status.browse_url);
  return (
    <KpiTile
      tone="done"
      label="Tracing"
      value="Up"
      icon={<PlugIcon />}
      meta={
        <>
          {status.project && (
            <span className="audit-mini">
              project <b>{status.project}</b>
            </span>
          )}
          {status.checked_at && <span className="audit-mini">checked {ago(status.checked_at, now)} ago</span>}
          {href && (
            <div className="audit-kpi-gap">
              <LinkButton size={phone ? "lg" : "sm"} href={href} target="_blank" icon={<GlobeIcon />}>
                Open Phoenix
              </LinkButton>
            </div>
          )}
        </>
      }
    />
  );
}
