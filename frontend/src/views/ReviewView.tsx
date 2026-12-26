import { useEffect, useState } from "react";
import { useParams } from "react-router";
import { ApiError, type ReviewPage, type TaskDetail } from "../api/client";
import { CommentsTab } from "../components/review/CommentsTab";
import { CriteriaCard } from "../components/review/CriteriaCard";
import { FilesTab } from "../components/review/FilesTab";
import { ModelBand } from "../components/review/ModelBand";
import { ReviewHeader } from "../components/review/ReviewHeader";
import { FilesCard, PastReviewsCard, RunsCard } from "../components/review/SideCards";
import { SummaryTab } from "../components/review/SummaryTab";
import { MergedNote, PhoneVerdictBar, VerdictBar } from "../components/review/VerdictBar";
import { useModelRun } from "../components/review/useModelRun";
import { useReviewParams } from "../components/review/useReviewParams";
import { useMerge, useVerdict } from "../components/review/useVerdict";
import { AlertIcon } from "../components/icons";
import { PageError } from "../components/shell";
import { BackLink, Callout, Card, EmptyState, LinkButton, Skeleton, UnderlineTabs, type UnderlineItem } from "../components/ui";
import { filterCounts, inFilter, kindOf, useReview } from "../reviews";
import { useTask } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const REFUSALS: Partial<Record<string, string>> = {
  github_off: "GitHub is off",
  repository_unknown: "Its repository is not known",
};

/**
 * The code review of a pull request (`/pulls/:pullId`): the pull request and branch facts, the review
 * model's verdict and findings, the comments grouped by file, the diff of every changed file, its
 * task's acceptance criteria, and the verdict that goes to GitHub. One without a task is reviewed the
 * same, without criteria and with nobody to ask. The route's handle says the page draws its own
 * heading (routes.tsx).
 */
export function ReviewView() {
  const { pullId = "" } = useParams();
  const phone = useIsMobile();
  const review = useReview(pullId);
  const taskId = review.data?.pr.task_id ?? null;
  const task = useTask(taskId);
  // Back to where the work is: the task when it has one, else the list.
  const back =
    taskId === null ? (
      <BackLink to="/pulls">Pull requests</BackLink>
    ) : (
      <BackLink to={`/tasks/${encodeURIComponent(taskId)}`}>{phone ? `Task ${taskId}` : (task.data?.title ?? taskId)}</BackLink>
    );

  // 404 is "no such pull request": the address is wrong. Retry could never succeed.
  if (review.error instanceof ApiError && review.error.status === 404) {
    return (
      <div className="rc-page">
        <BackLink to="/pulls">Pull requests</BackLink>
        <h1 className="visually-hidden">Pull request not found</h1>
        <Card>
          <EmptyState title="No such pull request" actions={<LinkButton to="/pulls">Open the list</LinkButton>}>
            The address is wrong, or Beacon has not read it from GitHub yet. Pick one from the list.
          </EmptyState>
        </Card>
      </div>
    );
  }
  if (review.error && !review.data) {
    const error = review.error;
    // 409 (GitHub is off, a repository nobody knows) arrives with a reason written for the operator.
    if (error instanceof ApiError && error.status === 409) {
      return (
        <div className="rc-page" data-focus-home tabIndex={-1}>
          {back}
          <h1 className="visually-hidden">Code review</h1>
          <Callout
            tone="idle"
            level={2}
            icon={<AlertIcon />}
            title={(error.code && REFUSALS[error.code]) ?? "It cannot be reviewed now"}
          >
            {error.message}
          </Callout>
        </div>
      );
    }
    return (
      <div className="rc-page" data-focus-home tabIndex={-1}>
        {back}
        <h1 className="visually-hidden">Code review</h1>
        <PageError title="Could not load the review" error={error} onRetry={() => void review.refetch()} />
      </div>
    );
  }
  if (!review.data) {
    return (
      <div className="rc-page">
        {back}
        <h1 className="visually-hidden">Code review</h1>
        <Skeleton kind="card" count={3} label="Loading the pull request" announce />
      </div>
    );
  }
  return (
    <div className="rc-page" data-focus-home tabIndex={-1}>
      {back}
      {review.error && (
        <PageError title="Could not refresh the review" error={review.error} tone="waiting" onRetry={() => void review.refetch()}>
          What is shown may be old.
        </PageError>
      )}
      <Review key={review.data.pr.pull_id} page={review.data} task={taskId === null ? undefined : task.data} phone={phone} />
    </div>
  );
}

function Review({
  page,
  task,
  phone,
}: {
  page: ReviewPage;
  task: TaskDetail | undefined;
  phone: boolean;
}) {
  const params = useReviewParams(phone);
  const pullId = page.pr.pull_id;
  const run = useModelRun(pullId, page);
  const form = useVerdict(pullId, page);
  const mergeForm = useMerge(pullId, page);
  const merged = page.pr.state === "merged";
  const counts = filterCounts(page.comments);
  const criteria = task?.criteria ?? [];
  const { tab } = params;

  // A finding leads to its comment: the Comments tab with the comment visible, then the focus on it.
  const [jump, setJump] = useState<string | null>(null);
  function jumpTo(commentId: string) {
    const comment = page.comments.find((c) => c.comment_id === commentId);
    const hidden = !comment || !inFilter(kindOf(comment), params.filter);
    // A phone's drafts list keeps the older comments behind a closed line: they are shown by their own filter.
    const older = phone && comment !== undefined && inFilter(kindOf(comment), "older");
    if (tab !== "comments" || hidden) params.openComments(!hidden ? null : older ? "older" : params.filters[0]);
    setJump(commentId);
  }
  useEffect(() => {
    if (jump === null || tab !== "comments") return;
    // Only once the filter in the address shows it: a comment behind a closed line, or one the filter
    // drops, is re-created when the filter changes and would lose the focus.
    const comment = page.comments.find((c) => c.comment_id === jump);
    if (comment && !inFilter(kindOf(comment), params.filter)) return;
    const card = document.getElementById(`comment-${jump}`);
    if (!card) return;
    card.scrollIntoView?.({ block: "center" });
    card.focus({ preventScroll: true });
    setJump(null);
  }, [jump, tab, params.filter, page.comments]);

  const items: UnderlineItem[] = params.tabs.map((key) => {
    const to = params.tabTo(key);
    switch (key) {
      case "comments":
        return { key, to, label: "Comments", count: counts.drafts };
      case "files":
        return { key, to, label: phone ? "Files" : "Files changed", count: page.files.length };
      case "summary":
        return { key, to, label: "Model summary" };
      case "criteria":
        return {
          key,
          to,
          label: `Criteria ${criteria.filter((c) => c.owner_checked_at !== null).length}/${criteria.length}`,
        };
    }
  });
  // A phone's Criteria tab only exists when the task has criteria.
  const shownItems = items.filter((item) => item.key !== "criteria" || criteria.length > 0);

  const band =
    tab === "summary" || (phone && tab !== "comments") ? null : (
      <ModelBand page={page} run={run} phone={phone} compact={tab === "files"} onJump={jumpTo} />
    );

  return (
    <>
      <ReviewHeader page={page} task={task} phone={phone} />
      {band}
      <div className="rc-tabs">
        <UnderlineTabs label="Review sections" items={shownItems} current={tab} phone={phone} />
        {!phone && tab === "files" && <p className="rc-tabs-hint">Every changed file with the comments under their lines</p>}
        {!phone && tab === "summary" && (
          <p className="rc-tabs-hint">The verdict band, opened: the whole summary and how the run went</p>
        )}
      </div>

      {tab === "comments" && (
        <div className="rc-columns">
          <div className="rc-main">
            <CommentsTab pullId={pullId} page={page} params={params} phone={phone} />
          </div>
          <div className="rc-side">
            {!phone && task && criteria.length > 0 && <CriteriaCard taskId={task.task_id} criteria={criteria} merged={merged} phone={false} />}
            {!phone && <FilesCard page={page} />}
            <RunsCard page={page} />
            <PastReviewsCard reviews={page.reviews} />
          </div>
        </div>
      )}
      {tab === "files" && <FilesTab pullId={pullId} page={page} params={params} phone={phone} />}
      {tab === "summary" && <SummaryTab page={page} run={run} onJump={jumpTo} />}
      {tab === "criteria" && task && criteria.length > 0 && <CriteriaCard taskId={task.task_id} criteria={criteria} merged={merged} phone />}

      {merged ? (
        <MergedNote page={page} />
      ) : phone ? (
        <PhoneVerdictBar form={form} merge={mergeForm} />
      ) : (
        <VerdictBar form={form} merge={mergeForm} />
      )}
    </>
  );
}
