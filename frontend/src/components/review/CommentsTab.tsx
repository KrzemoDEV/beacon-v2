import { useId, useRef, type ReactNode } from "react";
import type { ReviewComment as Comment, ReviewPage } from "../../api/client";
import {
  filterCounts,
  findingsOf,
  groupByFile,
  inFilter,
  kindOf,
  lineKey,
  readableText,
  splitPath,
  type CommentFilter,
  type FileGroup,
} from "../../reviews";
import { ChatIcon } from "../icons";
import { Button, EmptyState, SegmentedTabs, type SegmentedItem } from "../ui";
import { CodeIcon } from "./icons";
import { ReviewComment } from "./ReviewComment";
import type { ReviewParams } from "./useReviewParams";

const LABELS: Record<CommentFilter, string> = {
  all: "All",
  drafts: "Drafts",
  model: "Model",
  yours: "Yours",
  outdated: "Outdated",
  submitted: "Submitted",
  older: "Older",
};

/** The hue of a filter's dot: what it shows (outdated is amber, submitted green); the others have none. */
const TONES: Partial<Record<CommentFilter, SegmentedItem["tone"]>> = { outdated: "waiting", submitted: "done", older: "waiting" };

/** The file's path as the group heading: the folder quiet, the name strong. */
export function PathLabel({ path }: { path: string }) {
  const { dir, name } = splitPath(path);
  // <bdi> keeps a path's direction from leaking into the text around it; the controls are written out.
  return (
    <bdi>
      {dir && <span className="rc-dir">{readableText(dir)}</span>}
      <span className="rc-name">{readableText(name)}</span>
    </bdi>
  );
}

/**
 * The comments of the review: a filter (all, the model's, yours, outdated, submitted; on a phone drafts,
 * model, yours, older), then the comments grouped by file in the order of the pull request, each as a
 * card. The numbered ones are the findings of the verdict band.
 */
export function CommentsTab({
  pullId,
  page,
  params,
  phone,
}: {
  pullId: string;
  page: ReviewPage;
  params: ReviewParams;
  phone: boolean;
}) {
  const region = useRef<HTMLElement>(null);
  const counts = filterCounts(page.comments);
  const numbers = new Map(findingsOf(page).map((f) => [f.comment.comment_id, f.number]));
  const { filter, setFilter } = params;
  const shown = page.comments.filter((c) => inFilter(kindOf(c), filter));
  const groups = groupByFile(shown, page.files, page.runs);
  // A phone's Drafts list ends with its older comments behind one line, instead of a tab for them.
  const folded = phone && filter === "drafts";
  const older = folded ? groupByFile(page.comments.filter((c) => inFilter(kindOf(c), "older")), page.files, page.runs) : [];

  const items: SegmentedItem[] = params.filters.map((f) => ({
    value: f,
    label: LABELS[f],
    count: counts[f],
    tone: TONES[f],
  }));

  const card = (comment: Comment) => (
    <ReviewComment
      key={comment.comment_id}
      pullId={pullId}
      comment={comment}
      page={page}
      number={numbers.get(comment.comment_id)}
      phone={phone}
      onShowInDiff={() => params.openInDiff(comment.path, lineKey(comment.side, comment.line))}
      // The card that had the focus is gone: the list is where it goes.
      onRemoved={() => region.current?.focus()}
    />
  );

  return (
    <section ref={region} className="rc-comments" aria-label="Comments" tabIndex={-1}>
      {page.comments.length === 0 ? (
        <EmptyState
          title="No comments on this pull request."
          icon={<ChatIcon />}
          actions={
            page.files.length > 0 && (
              <Button variant="secondary" size={phone ? "lg" : "md"} icon={<CodeIcon />} onClick={() => params.openTab("files")}>
                {phone ? "Open files" : "Open files changed"}
              </Button>
            )
          }
        >
          Run the model review, or open {phone ? "Files" : "Files changed"} and {phone ? "tap" : "point at"} a line to
          draft one.
        </EmptyState>
      ) : (
        <>
          <SegmentedTabs label="Show comments" items={items} value={filter} onChange={(v) => setFilter(v as CommentFilter)} fill={phone} />
          {groups.length === 0 ? (
            <EmptyState size="sm" live title={`No ${LABELS[filter].toLowerCase()} comments.`}>
              <Button variant="ghost" size={phone ? "lg" : "sm"} onClick={() => setFilter(params.filters[0])}>
                Show {LABELS[params.filters[0]].toLowerCase()}
              </Button>
            </EmptyState>
          ) : (
            groups.map((group) => <Group key={group.path} group={group} params={params} phone={phone} card={card} />)
          )}
          {older.length > 0 && (
            <details className="rc-older">
              <summary>
                Submitted and outdated <span className="rc-count">{counts.older}</span>
              </summary>
              {older.map((group) => (
                <Group key={group.path} group={group} params={params} phone={phone} card={card} />
              ))}
            </details>
          )}
        </>
      )}
    </section>
  );
}

function Group({
  group,
  params,
  phone,
  card,
}: {
  group: FileGroup;
  params: ReviewParams;
  phone: boolean;
  card: (comment: Comment) => ReactNode;
}) {
  const head = useId();
  return (
    <section className="rc-group" aria-labelledby={head}>
      <header className="rc-group-head">
        <h3 id={head} className="rc-path" title={readableText(group.path)}>
          <PathLabel path={group.path} />
          <span className="rc-count">{group.comments.length}</span>
        </h3>
        {group.fresh && <span className="rc-fresh">new from the running review</span>}
        <Button
          variant="ghost"
          size={phone ? "lg" : "sm"}
          icon={<CodeIcon />}
          aria-label={`Open ${readableText(group.path)} in diff`}
          onClick={() => params.openInDiff(group.path)}
        >
          {phone ? "Diff" : "Open in diff"}
        </Button>
      </header>
      <div className="rc-cards">{group.comments.map(card)}</div>
    </section>
  );
}
