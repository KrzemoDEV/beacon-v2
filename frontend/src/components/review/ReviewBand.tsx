import { useId } from "react";
import type { ReviewFinding, ReviewKind, ReviewPage, ReviewRun } from "../../api/client";
import { RUN_TONE, currentRuns, readableText, sentence, shortModel, shortSha, standing } from "../../reviews";
import { ago, span } from "../../sessions";
import { AlertIcon, ChevronRightIcon, SparkleIcon } from "../icons";
import { Button, Callout, Lamp } from "../ui";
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
 * What is wrong with the change, as the page's main block: how the reviews of it stand in one
 * line, what they found, the worst first, and a line per reviewer. Low and dismissed findings are
 * folded. On the Files changed tab (`compact`) it is the one line, with the way back.
 */
export function ReviewBand({
  page,
  start,
  form,
  params,
  phone,
  compact,
}: {
  page: ReviewPage;
  start: StartControl;
  form: VerdictForm;
  params: ReviewParams;
  phone: boolean;
  compact: boolean;
}) {
  const { tone, title, text } = standing(page);
  if (compact) {
    return (
      <Callout
        compact
        tone={tone}
        level={2}
        title={title}
        actions={
          <Button variant="ghost" size={phone ? "lg" : "sm"} onClick={() => params.openTab("comments")}>
            Findings
            <ChevronRightIcon />
          </Button>
        }
      >
        {text}
      </Callout>
    );
  }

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
  const read = page.runs.find((r) => r.run_id === page.findings[0]?.run_id);

  return (
    <Callout
      tone={tone}
      level={2}
      icon={tone === "error" ? <AlertIcon /> : <SparkleIcon />}
      title={title}
      actions={page.pr.state !== "merged" && <StartButtons start={start} explain={runs.length === 0} phone={phone} />}
    >
      {text && <p className="rc-standing">{text}</p>}
      {page.findings_outdated && read && (
        <p className="rc-note">
          {read.commit_sha !== page.pr.head_sha
            ? `These findings are of ${shortSha(read.commit_sha)}; the pull request is at ${shortSha(page.pr.head_sha)} now.`
            : `These findings are of the changes against ${readableText(read.base_branch ?? "another branch")}; the pull request goes into ${readableText(page.pr.base_branch)} now.`}{" "}
          Review it again to see which still hold.
        </p>
      )}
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
    </Callout>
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

/** The two ways to start a review, with why not, or what it would wait for, beside them. */
function StartButtons({ start, explain, phone }: { start: StartControl; explain: boolean; phone: boolean }) {
  const hintId = useId();
  const hint = start.unavailable
    ? sentence(start.unavailable)
    : start.waitsFor
      ? `It would wait: ${start.waitsFor}.`
      : explain
        ? "On your machine, read only. Three reviews: one that knows the goal, one that does not, one by a second model."
        : null;
  return (
    <>
      {KINDS.map(({ kind, label }) => (
        <Button
          key={kind}
          variant="secondary"
          size={phone ? "lg" : "md"}
          loading={start.pending === kind}
          aria-disabled={start.unavailable !== null || start.pending !== null || undefined}
          aria-describedby={hint ? hintId : undefined}
          onClick={() => start.start(kind)}
        >
          {label}
        </Button>
      ))}
      {hint && (
        <span id={hintId} className="rc-hint">
          {hint}
        </span>
      )}
      {start.error && (
        <span role="alert" className="rc-error">
          {start.error}
        </span>
      )}
    </>
  );
}
