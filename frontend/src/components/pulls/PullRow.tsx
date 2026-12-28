import { Link } from "react-router";
import type { PullSummary } from "../../api/client";
import { pullPath, repoName, reviewersMark, yourMark } from "../../pulls";
import { readableText, safeHttpUrl } from "../../reviews";
import { ago } from "../../sessions";
import { PullRequestIcon } from "../review/icons";
import { BoardIcon, ChevronRightIcon, FolderIcon } from "../icons";
import { IconChip, StatusPill, Tag } from "../ui";
import { CiIcon } from "./CiIcon";

const CHIP_TONE = { open: "working", merged: "done", closed: "idle" } as const;

/**
 * A pull request as one row: what it is (repository and number, title, author, age), what it belongs
 * to, and how its review stands (yours, Beacon's reviewers'), or that Beacon cannot read it from GitHub. The whole row is the link to its review. The
 * title, the author and the branch are other people's text: shown as text, control characters written out.
 */
export function PullRow({ pull, slug, now }: { pull: PullSummary; slug: string | undefined; now: number }) {
  const marks = [yourMark(pull.review), reviewersMark(pull.reviewed)].filter((mark) => mark !== null);
  return (
    <li className="pl-row">
      <IconChip tone={CHIP_TONE[pull.state]}>
        <PullRequestIcon />
      </IconChip>
      <div className="pl-text">
        <p className="pl-place">
          {repoName(pull.repo)} <b>#{pull.number}</b>
        </p>
        <h3 className="pl-title">
          <Link className="pl-link" to={pullPath(pull.pull_id)}>
            <bdi>{readableText(pull.title) || `Pull request ${pull.number}`}</bdi>
          </Link>
        </h3>
        <p className="pl-meta">
          {pull.author && (
            <>
              <bdi>{readableText(pull.author)}</bdi>
              {" · "}
            </>
          )}
          opened <time dateTime={pull.created_at}>{ago(pull.created_at, now)} ago</time>
          {" · updated "}
          <time dateTime={pull.updated_at}>{ago(pull.updated_at, now)} ago</time>
        </p>
      </div>
      <div className="pl-tags">
        {pull.draft && <Tag>draft</Tag>}
        {pull.from_fork && <Tag tone="waiting">from a fork</Tag>}
        {pull.task_id !== null && (
          <Tag icon={<BoardIcon />} tone="tasks">
            task
          </Tag>
        )}
        {slug && (
          <Tag icon={<FolderIcon />} title={slug}>
            {slug}
          </Tag>
        )}
      </div>
      <div className="pl-marks">
        <CiMark pull={pull} />
        {!pull.readable && <StatusPill tone="waiting" label="cannot be read" size="sm" />}
        {marks.length === 0 && pull.readable ? (
          <StatusPill tone="stale" label="not reviewed" size="sm" />
        ) : (
          marks.map((mark) => <StatusPill key={mark.label} tone={mark.tone} label={mark.label} size="sm" />)
        )}
      </div>
      <span className="pl-open" aria-hidden="true">
        <ChevronRightIcon />
      </span>
    </li>
  );
}

const CI_LABELS = { passed: "CI passed", failed: "CI failed", pending: "CI running", unknown: "CI unknown" } as const;

/**
 * The checks of the head commit as one icon, a link to the failing one. An open pull request whose
 * checks were not read is unknown, never passed; one without checks shows nothing.
 */
function CiMark({ pull }: { pull: PullSummary }) {
  const state = pull.ci?.state ?? (pull.state === "open" ? "unknown" : "none");
  if (state === "none") return null;
  const check = pull.ci?.check ? readableText(pull.ci.check) : null;
  const label = check === null ? CI_LABELS[state] : `${CI_LABELS[state]}: ${check}`;
  const href = state === "failed" && pull.ci?.url ? safeHttpUrl(pull.ci.url) : null;
  const icon = <CiIcon state={state} label={label} />;
  if (!href) return icon;
  return (
    <a className="pl-ci" href={href} target="_blank" rel="noreferrer">
      {icon}
    </a>
  );
}
