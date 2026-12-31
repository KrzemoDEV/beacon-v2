import { useState } from "react";
import { useParams } from "react-router";
import { ApiError, type ReviewPage, type TaskDetail } from "../api/client";
import { ChecksFold } from "../components/review/ChecksFold";
import { CommentsTab } from "../components/review/CommentsTab";
import { FilesTab } from "../components/review/FilesTab";
import { PurposeCard } from "../components/review/PurposeCard";
import { ReviewBand } from "../components/review/ReviewBand";
import { ReviewHeader } from "../components/review/ReviewHeader";
import { PastReviewsCard, RunsCard } from "../components/review/SideCards";
import { MergedNote, PhoneVerdictBar, VerdictBar } from "../components/review/VerdictBar";
import { REVIEW_TABS, useReviewParams, type ReviewTab } from "../components/review/useReviewParams";
import { useStartReview } from "../components/review/useStartReview";
import { useMerge, useVerdict } from "../components/review/useVerdict";
import { AlertIcon } from "../components/icons";
import { SummaryBlock } from "../components/tldr/SummaryBlock";
import { PageError } from "../components/shell";
import { BackLink, Callout, Card, EmptyState, LinkButton, Skeleton, UnderlineTabs, type UnderlineItem } from "../components/ui";
import { filterCounts, reviewChars, useReview } from "../reviews";
import { useTask } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const REFUSALS: Partial<Record<string, string>> = {
  github_off: "GitHub is off",
  repository_unknown: "Its repository is not known",
};

/**
 * The code review of a pull request (`/pulls/:pullId`), in the order it is decided: what the
 * reviewers found, what it is for, then the comments and the diff of every changed file, with the
 * verdict that goes to GitHub at hand. One without a task is reviewed the same, with nobody to ask.
 * The route's handle says the page draws its own heading (routes.tsx).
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
  // Without comments the page opens on the code. Settled once for the visit: the first comment drafted
  // on the diff must not move the page to the other tab.
  const [landing] = useState<ReviewTab>(() => (page.comments.length > 0 ? "comments" : "files"));
  const params = useReviewParams(phone, landing);
  const pullId = page.pr.pull_id;
  const start = useStartReview(pullId, page);
  const form = useVerdict(pullId, page);
  const mergeForm = useMerge(pullId, page);
  const { tab } = params;

  const tabs = [landing, ...REVIEW_TABS.filter((key) => key !== landing)];
  const items: UnderlineItem[] = tabs.map((key) => ({
    key,
    to: params.tabTo(key),
    ...(key === "comments"
      ? { label: "Comments", count: filterCounts(page.comments).drafts }
      : { label: phone ? "Files" : "Files changed", count: page.files.length }),
  }));

  return (
    <>
      <ReviewHeader page={page} task={task} phone={phone} />
      <ReviewBand page={page} start={start} form={form} params={params} phone={phone} />
      <SummaryBlock
        kind="review"
        source={pullId}
        chars={reviewChars(page)}
        place="page"
        level={2}
        hint="What it is for and the open findings, in Polish and English."
      />
      {page.ci && <ChecksFold ci={page.ci} />}
      <PurposeCard page={page} task={task} phone={phone} />
      <div className="rc-tabs">
        <UnderlineTabs label="Review sections" items={items} current={tab} phone={phone} />
      </div>

      {tab === "files" ? (
        <FilesTab pullId={pullId} page={page} params={params} phone={phone} />
      ) : (
        <div className="rc-columns">
          <div className="rc-main">
            <CommentsTab pullId={pullId} page={page} params={params} phone={phone} />
          </div>
          <div className="rc-side">
            <RunsCard page={page} />
            <PastReviewsCard reviews={page.reviews} />
          </div>
        </div>
      )}

      {page.pr.state === "merged" ? (
        <MergedNote page={page} />
      ) : phone ? (
        <PhoneVerdictBar form={form} merge={mergeForm} />
      ) : (
        <VerdictBar form={form} merge={mergeForm} />
      )}
    </>
  );
}
