import { useId, useState } from "react";
import type { ReviewPage, ReviewRun } from "../../api/client";
import {
  filesRead,
  findingsOf,
  finishedRun,
  openRun,
  readableText,
  shortSha,
  skipReason,
  summaryParts,
  tookSeconds,
  verdictLook,
} from "../../reviews";
import { ago, span } from "../../sessions";
import { AlertIcon, ChevronDownIcon, RefreshIcon, SparkleIcon } from "../icons";
import { Button, Callout, Select } from "../ui";
import { FindingRow } from "./FindingRow";
import { BodyText } from "./ReviewText";
import type { ModelRunControl } from "./useModelRun";

/** The run's steps as a bar: one segment per file, one for the whole pull request. */
export function StepBar({ run }: { run: ReviewRun }) {
  const total = run.units_total ?? 0;
  if (total === 0) return null;
  return (
    <div
      className="rc-steps"
      role="progressbar"
      aria-label="Steps of the review"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={run.units_done}
      aria-valuetext={`${run.units_done} of ${total} steps done`}
    >
      {Array.from({ length: total }, (_, i) => (
        <span key={i} data-state={i < run.units_done ? "done" : i === run.units_done && run.status === "running" ? "now" : "todo"} />
      ))}
    </div>
  );
}

/**
 * Where a running review is: it reads one changed file per step, then the whole pull request once
 * (the last step). The file it is on comes from the server when it knows it.
 */
function RunProgress({ run }: { run: ReviewRun }) {
  if (run.status !== "running" || !run.units_total) return null;
  const files = run.units_total - 1;
  const step =
    run.units_done < files
      ? `Reading file ${run.units_done + 1} of ${files}`
      : "Writing the summary of the whole pull request";
  return (
    <div className="rc-progress">
      <div className="rc-progress-line">
        <strong>{step}</strong>
        <span className="rc-mono">
          {run.units_done} of {run.units_total} steps
        </span>
      </div>
      <StepBar run={run} />
      {run.current_path && (
        <code className="rc-progress-path">
          <bdi>{readableText(run.current_path)}</bdi>
        </code>
      )}
    </div>
  );
}

/**
 * "Run again" and what it does; Run model review for a pull request nobody has read. With two or
 * more models on the review endpoint, the model to run it with comes first (the reviewer role's
 * is preselected).
 */
export function RunButton({
  run,
  again,
  running,
  size,
}: {
  run: ModelRunControl;
  again: boolean;
  running: boolean;
  size: "sm" | "md" | "lg";
}) {
  const reasonId = useId();
  const blocked = running || run.unavailable !== null;
  return (
    <>
      {run.models.length > 1 && !blocked && (
        <Select
          label="Model"
          value={run.model ?? ""}
          onChange={run.pick}
          options={run.models.map((m) => ({ value: m, label: run.remote.includes(m) ? `${m} · OpenRouter` : m }))}
        />
      )}
      <Button
        variant="secondary"
        size={size}
        icon={again ? <RefreshIcon /> : <SparkleIcon />}
        loading={run.pending}
        aria-disabled={blocked || undefined}
        aria-describedby={blocked ? reasonId : undefined}
        onClick={run.start}
      >
        {again ? "Run again" : "Run model review"}
      </Button>
      <span id={reasonId} className="rc-hint">
        {running
          ? "Available when this run ends."
          : run.unavailable !== null
            ? `Not available: ${run.unavailable}`
            : again
              ? "Replaces the drafts you have not touched."
              : null}
      </span>
      {run.error && (
        <span role="alert" className="rc-error">
          {run.error}
        </span>
      )}
    </>
  );
}

/**
 * The model's review as the page's first block (guide: the verdict band): its verdict in its colour,
 * the numbered findings that lead to their comments, how the run went, and Run again. A running
 * review shows its progress instead, a failed one its error. On the Files changed tab (`compact`) it
 * is one line that opens on demand.
 */
export function ModelBand({
  page,
  run,
  phone,
  compact = false,
  onJump,
}: {
  page: ReviewPage;
  run: ModelRunControl;
  phone: boolean;
  compact?: boolean;
  onJump: (commentId: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const latest = page.runs[0];
  const open = openRun(page.runs);
  const size = phone ? "lg" : "md";

  if (!latest) {
    return (
      <Callout
        tone="idle"
        level={2}
        icon={<SparkleIcon />}
        title="Review model · not run"
        actions={<RunButton run={run} again={false} running={false} size={size} />}
      >
        <p className="rc-lead">No model has read this pull request.</p>
        <p className="rc-quiet">
          A separate model reads each changed file with the code around it (the whole file, its tests and its
          usages), then the whole pull request, and drafts comments that quote the code they rely on. It never
          submits anything.
        </p>
      </Callout>
    );
  }

  const finished = finishedRun(page.runs);
  const findings = findingsOf(page);
  const finishedLook = finished ? verdictLook(finished.verdict) : null;

  if (open) {
    return (
      <Callout
        tone="working"
        level={2}
        icon={<SparkleIcon />}
        title={`Review model · ${open.status}`}
        actions={<RunButton run={run} again running size={size} />}
      >
        <p className="rc-lead">
          {open.status === "queued"
            ? "Waiting for the worker to pick the review up."
            : "Reading the changed files one by one, then the whole pull request."}
        </p>
        <RunProgress run={open} />
        <p className="rc-quiet">
          <strong>
            {open.comment_count} new {open.comment_count === 1 ? "draft" : "drafts"} so far
          </strong>
          {open.started_at && (
            <>
              {" · started "}
              <time dateTime={open.started_at}>{ago(open.started_at)} ago</time> on {shortSha(open.commit_sha)}
            </>
          )}
          {finished && finishedLook && ` · last finished run: ${finishedLook.word}, ${plural(findings.length, "finding")}`}
        </p>
        <p className="rc-quiet">
          New drafts appear in the comments as they come. When the run finishes, the drafts of the last run you
          have not touched are replaced; yours stay. You can submit now: what is drafted then goes with it.
        </p>
      </Callout>
    );
  }

  if (latest.status === "failed") {
    return (
      <Callout
        tone="error"
        level={2}
        icon={<AlertIcon />}
        title="Review model · run failed"
        actions={<RunButton run={run} again running={false} size={size} />}
      >
        <p className="rc-lead">{latest.error ?? "The run stopped without saying why."}</p>
        <p className="rc-quiet">
          It read {latest.units_done} of {latest.units_total ?? "?"} steps on {shortSha(latest.commit_sha)}
          {finished && " · the drafts of the run before it are still here"}.
        </p>
      </Callout>
    );
  }

  // A finished run: `latest` is done.
  const look = verdictLook(latest.verdict);
  const { lead, rest } = summaryParts(latest);
  const state = latest.status;
  const skipped = latest.skipped;
  const read = filesRead(latest);
  const took = tookSeconds(latest);
  const stats = (
    <p className="rc-stats">
      <span>
        <b>{latest.comment_count}</b> drafted
      </span>
      <span>
        <b>{latest.repeat_count}</b> repeat{latest.repeat_count === 1 ? "" : "s"} dropped
      </span>
      <span>
        <b>{latest.unverified_count}</b> dropped without proof
      </span>
      <span className="rc-quiet">
        <span className="rc-mono">{latest.model}</span>
        {read !== null && ` · ${read} ${read === 1 ? "file" : "files"} + summary`}
        {took !== null && ` · took ${span(took)}`} · <time dateTime={latest.created_at}>{ago(latest.created_at)} ago</time>
      </span>
    </p>
  );

  if (compact && !expanded) {
    return (
      <Callout
        compact
        tone={state === "superseded" ? "waiting" : look.tone}
        level={2}
        title={`Review model · ${look.word}${state === "superseded" ? " · on an older commit" : ""}`}
        extra={plural(findings.length, "finding")}
        actions={
          <Button
            variant="ghost"
            size={phone ? "lg" : "sm"}
            icon={<ChevronDownIcon />}
            aria-expanded={false}
            onClick={() => setExpanded(true)}
          >
            Show findings
          </Button>
        }
      >
        {lead || "The review finished without a summary."}
      </Callout>
    );
  }

  return (
    <Callout
      tone={look.tone}
      level={2}
      icon={<SparkleIcon />}
      title={`Review model · ${look.word}`}
      extra={
        <>
          {stats}
          {state === "superseded" && (
            <p className="rc-note" data-tone="waiting">
              This review read {shortSha(latest.commit_sha)}; the pull request is at {shortSha(page.pr.head_sha)} now, so
              its findings may be out of date.
            </p>
          )}
          {(rest.length > 0 || skipped.length > 0) && (
            <details className="rc-more">
              <summary>
                <ChevronDownIcon />
                Whole summary
              </summary>
              <div className="rc-summary">
                {rest.map((part, i) => (
                  <BodyText key={i} text={part} />
                ))}
                <SkippedNote run={latest} page={page} />
              </div>
            </details>
          )}
        </>
      }
      actions={
        <>
          <RunButton run={run} again running={false} size={size} />
          {compact && (
            <Button variant="ghost" size={size} onClick={() => setExpanded(false)}>
              Show less
            </Button>
          )}
        </>
      }
    >
      <p className="rc-lead">{lead || "The review finished without a summary."}</p>
      {findings.length > 0 && (
        <ol className="rc-findings" aria-label="Findings">
          {findings.map((finding) => (
            <FindingRow key={finding.comment.comment_id} finding={finding} phone={phone} onJump={onJump} />
          ))}
        </ol>
      )}
      {findings.length === 0 && latest.comment_count === 0 && (
        <p className="rc-quiet">It drafted no comments.</p>
      )}
    </Callout>
  );
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** The files the model did not read, with the reason: "Not reviewed: docs/logo.png (binary)". */
export function SkippedNote({ run, page }: { run: ReviewRun; page: ReviewPage }) {
  if (run.skipped.length === 0) return null;
  return (
    <p className="rc-skipped">
      <AlertIcon />
      <span>
        <strong>Not reviewed:</strong>{" "}
        {run.skipped.map((s, i) => (
          <span key={s.path}>
            {i > 0 && ", "}
            <code>
              <bdi>{readableText(s.path)}</bdi>
            </code> ({skipReason(s.reason, page.files.find((f) => f.path === s.path))})
          </span>
        ))}
        .
      </span>
    </p>
  );
}
