import { useId } from "react";
import { Link } from "react-router";
import type { CodeReview, ReviewPage, ReviewRun } from "../../api/client";
import { formatCompact, formatCost } from "../../llmFormat";
import { RUN_TONE, readableText, safeHttpUrl, sentence, shortModel, shortSha } from "../../reviews";
import { ago, span } from "../../sessions";
import { CheckSquareIcon, FileIcon, SparkleIcon } from "../icons";
import { Card, SectionHeader, StatusPill } from "../ui";
import { Changes } from "./ReviewHeader";
import { PathLabel } from "./CommentsTab";
import { fileNote, Stat } from "./FilesTab";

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

/** Every run of the pull request, newest first: what read which commit where, and what it took. */
export function RunsCard({ page }: { page: ReviewPage }) {
  const titleId = useId();
  if (page.runs.length === 0) return null;
  return (
    <Card as="section" aria-labelledby={titleId} flush className="rc-card">
      <SectionHeader id={titleId} tone="review" title="Review runs" caption="On your machines, read only" icon={<SparkleIcon />} />
      <ul className="rc-rows">
        {page.runs.map((run) => (
          <RunRow key={run.run_id} page={page} run={run} />
        ))}
      </ul>
    </Card>
  );
}

function RunRow({ page, run }: { page: ReviewPage; run: ReviewRun }) {
  const against = run.base_branch;
  const facts = [
    `on ${shortSha(run.commit_sha)}` + (against !== null && against !== page.pr.base_branch ? ` against ${readableText(against)}` : ""),
    run.machine,
    run.seconds !== null && span(run.seconds),
    formatCost(run.cost_usd),
    run.tool_calls !== null && `${run.tool_calls} tool calls`,
    run.blocked_calls !== null && run.blocked_calls > 0 && `${run.blocked_calls} refused by the guard`,
    run.tokens && `${formatCompact(Object.values(run.tokens).reduce((sum, n) => sum + n, 0))} tokens`,
  ];
  return (
    <li className="rc-row">
      <div className="rc-row-head">
        <StatusPill size="sm" tone={RUN_TONE[run.status]} label={run.status === "superseded" ? "outdated" : run.status} />
        <span className="rc-mono">{shortModel(run.model)}</span>
        <time className="rc-quiet rc-mono" dateTime={run.created_at}>
          {ago(run.created_at)} ago
        </time>
      </div>
      {run.error && <p className="rc-row-text">{sentence(run.error)}</p>}
      <p className="rc-quiet rc-row-foot">{facts.filter(Boolean).join(" · ")}</p>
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
