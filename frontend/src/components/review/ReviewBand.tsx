import { useId } from "react";
import type { ReviewFinding, ReviewKind, ReviewPage, ReviewRun } from "../../api/client";
import { RUN_TONE, changedSince, currentRuns, sentence, shortModel, standing } from "../../reviews";
import { ago, span } from "../../sessions";
import { AlertIcon, SparkleIcon } from "../icons";
import { Button, Lamp } from "../ui";
import { FindingCard } from "./FindingCard";
import { Fold } from "./PurposeCard";
import type { ReviewParams } from "./useReviewParams";
import type { StartControl } from "./useStartReview";
import type { VerdictForm } from "./useVerdict";

const KINDS: { kind: ReviewKind; label: string }[] = [
  { kind: "single", label: "Review" },
  { kind: "full", label: "Three reviews" },
];

/** What a reviewer knew beforehand: two that know the goal look in the same places. */
const BRIEFED = {
  with: "knows the goal",
  without: "without the goal",
  missing: "without the goal",
  waiting: "the goal is being written",
} as const;

/**
 * What is wrong with the change, first on the page: how the reviews of it stand in one line, in the
 * hue of the outcome, with the buttons that start one at its end; under it what they found, the
 * worst first, and who read it. Low and dismissed findings are folded. A clean review stays one low
 * band. On a phone the buttons come last, after what they would replace.
 */
export function ReviewBand({
  page,
  start,
  form,
  params,
  phone,
}: {
  page: ReviewPage;
  start: StartControl;
  form: VerdictForm;
  params: ReviewParams;
  phone: boolean;
}) {
  const { tone, title, text } = standing(page);
  const runs = currentRuns(page);
  const open = page.findings.filter((f) => f.state === "open");
  const first = open.filter((f) => f.severity !== "low");
  const low = open.filter((f) => f.severity === "low");
  const dismissed = page.findings.filter((f) => f.state === "dismissed");
  const cards = (list: ReviewFinding[]) =>
    list.map((finding) => (
      <FindingCard key={finding.finding_id} page={page} finding={finding} phone={phone} level={3} params={params} form={form} />
    ));
  // The headline already says what these wait for, or why the only one failed.
  const said = runs.every((r) => r.status === "queued") || runs.length === 1;
  // While the present changes have no review the headline says what the findings are of.
  const read = runs.length > 0 && page.findings_outdated ? page.runs.find((r) => r.run_id === page.findings[0]?.run_id) : undefined;
  const buttons = page.pr.state !== "merged" && <StartButtons start={start} again={page.runs.length > 0} phone={phone} />;

  return (
    <section className="ui-callout ui-hue rc-band" data-tone={tone}>
      <div className="rc-band-head">
        <span className="ui-callout-icon" aria-hidden="true">
          {tone === "error" || (tone === "waiting" && runs.some((r) => r.status === "failed")) ? <AlertIcon /> : <SparkleIcon />}
        </span>
        <div className="rc-band-words">
          <h2 className="ui-callout-title">{title}</h2>
          {text && <p className="rc-standing">{text}</p>}
        </div>
      </div>
      {!phone && buttons}
      {page.brief?.status === "failed" && (
        <p className="rc-hint">No goal: the reviewer goes without a brief. {sentence(page.brief.error ?? "")}</p>
      )}
      {read && <p className="rc-note">The findings here are of an earlier review. {changedSince(page, read)}</p>}
      {page.findings.length > 0 && (
        <div className="rc-findings" role="group" aria-label="Findings">
          {cards(first)}
          {low.length > 0 && <Fold label={`${low.length} low`}>{cards(low)}</Fold>}
          {dismissed.length > 0 && <Fold label={`${dismissed.length} dismissed`}>{cards(dismissed)}</Fold>}
        </div>
      )}
      {runs.length > 0 && (
        <ul className="rc-runs" aria-label="Reviews of these changes">
          {runs.map((run) => (
            <RunLine key={run.run_id} run={run} findings={page.findings} said={said} />
          ))}
        </ul>
      )}
      {phone && buttons}
    </section>
  );
}

/** One reviewer of the present changes: its model, what it knew, and where it is or what came of it. */
function RunLine({ run, findings, said }: { run: ReviewRun; findings: ReviewFinding[]; said: boolean }) {
  const count = findings.filter((f) => f.run_id === run.run_id).length;
  const state = {
    queued: said || run.brief === "waiting" ? "waiting" : (run.waits_for ?? "waiting"),
    running: `reading${run.machine ? ` on ${run.machine}` : ""}${run.started_at ? `, for ${ago(run.started_at)}` : ""}`,
    done: `${count === 0 ? "nothing found" : count === 1 ? "1 finding" : `${count} findings`}${run.seconds !== null ? ` in ${span(run.seconds)}` : ""}`,
    failed: said ? "failed" : `failed: ${run.error ?? "it did not say why"}`,
    superseded: "outdated",
  }[run.status];
  return (
    <li>
      <Lamp tone={RUN_TONE[run.status]} pulse={run.status === "running"} />
      <span>
        <b>{shortModel(run.model)}</b>
        {run.brief && <span className="rc-quiet"> · {BRIEFED[run.brief]}</span>}
        <span> · {state}</span>
      </span>
    </li>
  );
}

/** The two ways to start a review, with why not, or what it would wait for, under them. */
function StartButtons({ start, again, phone }: { start: StartControl; again: boolean; phone: boolean }) {
  const hintId = useId();
  const hint = start.unavailable
    ? sentence(start.unavailable)
    : start.waitsFor
      ? `It would wait: ${start.waitsFor}.`
      : null;
  return (
    <>
      <div className="rc-band-actions">
        {KINDS.map(({ kind, label }) => (
          <Button
            key={kind}
            variant="secondary"
            size={phone ? "lg" : "sm"}
            loading={start.pending === kind}
            aria-disabled={start.unavailable !== null || start.pending !== null || undefined}
            aria-describedby={hint ? hintId : undefined}
            onClick={() => start.start(kind)}
          >
            {again && kind === "single" ? "Review again" : label}
          </Button>
        ))}
      </div>
      {hint && (
        <p id={hintId} className="rc-hint">
          {hint}
        </p>
      )}
      {start.error && (
        <p role="alert" className="rc-error">
          {start.error}
        </p>
      )}
    </>
  );
}
