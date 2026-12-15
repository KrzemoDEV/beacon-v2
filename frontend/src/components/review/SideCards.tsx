import { useId } from "react";
import { Link } from "react-router";
import type { CodeReview, ReviewPage, ReviewRun } from "../../api/client";
import { RUN_TONE, filesRead, openRun, runState, safeHttpUrl, shortSha, tookSeconds, type RunState } from "../../reviews";
import { ago, span } from "../../sessions";
import { CheckSquareIcon, FileIcon, SparkleIcon } from "../icons";
import { Card, FactList, FactRow, SectionHeader, StatusPill } from "../ui";
import { Changes } from "./ReviewHeader";
import { PathLabel } from "./CommentsTab";
import { fileNote, Stat } from "./FilesTab";
import { RunButton, StepBar } from "./ModelBand";
import type { ModelRunControl } from "./useModelRun";

const EVENT_WORDS = { COMMENT: "Comment", REQUEST_CHANGES: "Request changes", APPROVE: "Approve" } as const;

/** The changed files, compact: each leads to its diff. */
export function FilesCard({ page }: { page: ReviewPage }) {
  const titleId = useId();
  const { files } = page;
  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader
        id={titleId}
        tone="neutral"
        title="Files"
        caption={`${files.length} changed`}
        icon={<FileIcon />}
        end={
          <span className="rc-quiet rc-mono">
            <Changes page={page} />
          </span>
        }
      />
      <ul className="rc-sidefiles">
        {files.map((file) => {
          const note = fileNote(file);
          return (
            <li key={file.path}>
              <Link
                className="rc-sidefile"
                to={{ search: `?${new URLSearchParams({ tab: "files", file: file.path }).toString()}` }}
              >
                <span className="rc-file-path">
                  <PathLabel path={file.path} />
                </span>
                <span className="rc-file-meta">
                  {note && <span className="rc-quiet">{note}</span>}
                  <Stat file={file} />
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}

/** A run's state as the pill's word: "superseded" is a finished run on an older commit. */
export function RunPill({ state }: { state: RunState }) {
  return <StatusPill size="sm" tone={RUN_TONE[state]} label={state} />;
}

/** The model's runs, newest first: its state, when, and what came of it. */
export function RunsCard({ page }: { page: ReviewPage }) {
  const titleId = useId();
  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader id={titleId} tone="review" title="Model runs" caption="A model drafts; it never submits" icon={<SparkleIcon />} />
      {page.runs.length === 0 ? (
        <p className="rc-quiet">No model has read this pull request yet.</p>
      ) : (
        <ul className="rc-rows">
          {page.runs.map((run) => (
            <RunRow key={run.run_id} run={run} head={page.pr.head_sha} />
          ))}
        </ul>
      )}
    </Card>
  );
}

function RunRow({ run, head }: { run: ReviewRun; head: string }) {
  const state = runState(run, head);
  const took = tookSeconds(run);
  const drafts = `${run.comment_count} ${run.comment_count === 1 ? "draft" : "drafts"}`;
  return (
    <li className="rc-row">
      <div className="rc-row-head">
        <RunPill state={state} />
        <span className="rc-mono">{run.run_id}</span>
        <time className="rc-quiet rc-mono" dateTime={run.created_at}>
          {ago(run.created_at)} ago
        </time>
      </div>
      <p className="rc-row-text">
        {run.status === "failed" ? (
          (run.error ?? "The run stopped without saying why.")
        ) : run.status === "running" || run.status === "queued" ? (
          <>
            {run.status === "queued"
              ? "Waiting for the worker."
              : `Step ${Math.min(run.units_done + 1, run.units_total ?? run.units_done + 1)} of ${run.units_total ?? "?"}`}
            {` · ${drafts} so far`}
          </>
        ) : (
          <>
            {drafts} on {shortSha(run.commit_sha)}
            {took !== null && ` · took ${span(took)}`}
          </>
        )}
      </p>
    </li>
  );
}

/** What was sent to GitHub: the verdict, when, the text, the commit and the way to read it there. */
export function PastReviewsCard({ reviews }: { reviews: CodeReview[] }) {
  const titleId = useId();
  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader id={titleId} tone="neutral" title="Past reviews" caption="Sent to GitHub" icon={<CheckSquareIcon />} />
      {reviews.length === 0 ? (
        <p className="rc-quiet">Nothing has been submitted yet.</p>
      ) : (
        <ul className="rc-rows">
          {reviews.map((review) => {
            const href = safeHttpUrl(review.github_url);
            return (
              <li key={review.review_id} className="rc-row">
                <div className="rc-row-head">
                  <StatusPill
                    size="sm"
                    tone={review.state === "submitted" ? "done" : review.state === "failed" ? "error" : "working"}
                    label={review.state}
                  />
                  <span>{EVENT_WORDS[review.event]}</span>
                  <time className="rc-quiet rc-mono" dateTime={review.created_at}>
                    {ago(review.created_at)} ago
                  </time>
                </div>
                {review.body && <p className="rc-row-text rc-pre">{review.body}</p>}
                {review.error && (
                  <p role="alert" className="rc-error">
                    {review.error}
                  </p>
                )}
                <p className="rc-quiet rc-row-foot">
                  on <span className="rc-mono">{shortSha(review.commit_sha)}</span>
                  {!review.body && ", no text"}
                  {href && (
                    <>
                      {" · "}
                      <a href={href} target="_blank" rel="noopener noreferrer">
                        Open on GitHub
                      </a>
                    </>
                  )}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

/** How the latest run went, fact by fact, with the way to run another. */
export function RunFacts({
  page,
  run,
  controls,
  phone,
}: {
  page: ReviewPage;
  run: ReviewRun;
  controls: ModelRunControl;
  phone: boolean;
}) {
  const titleId = useId();
  const state = runState(run, page.pr.head_sha);
  const read = filesRead(run);
  const took = tookSeconds(run);
  const open = run.status === "queued" || run.status === "running";
  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader
        id={titleId}
        tone="review"
        title="Run facts"
        caption="Each file with the code around it, then the whole PR"
        icon={<SparkleIcon />}
      />
      <div className="rc-run-progress">
        <div className="rc-progress-line">
          <strong>
            {open
              ? `Running: ${run.units_done} of ${run.units_total ?? "?"} steps`
              : run.status === "failed"
                ? "Stopped"
                : `Done: ${read ?? "?"} ${read === 1 ? "file" : "files"} and the summary`}
          </strong>
          <span className="rc-mono">
            {run.units_done} of {run.units_total ?? "?"} steps
          </span>
        </div>
        <StepBar run={run} />
      </div>
      <FactList labelWidth={phone ? 96 : 84}>
        <FactRow label="Status" value={<RunPill state={state} />} />
        <FactRow label="Model" mono value={run.model} />
        <FactRow label="Commit" mono value={`${shortSha(run.commit_sha)}${run.commit_sha === page.pr.head_sha ? " (head)" : " (older)"}`} />
        <FactRow
          label="Started"
          value={
            <>
              <time dateTime={run.created_at}>{ago(run.created_at)} ago</time>
              {took !== null && ` · took ${span(took)}`}
            </>
          }
        />
        <FactRow label="Drafted" value={`${run.comment_count} ${run.comment_count === 1 ? "comment" : "comments"}`} />
        <FactRow label="Repeats" value={`${run.repeat_count} dropped, said before`} />
        <FactRow label="No proof" value={`${run.unverified_count} dropped: quote not in the code`} />
        <FactRow label="Run" mono value={run.run_id} />
      </FactList>
      <div className="rc-run-again">
        <RunButton run={controls} again running={openRun(page.runs) !== undefined} size={phone ? "lg" : "md"} />
      </div>
    </Card>
  );
}
