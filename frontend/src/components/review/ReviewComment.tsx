import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type ReviewComment as Comment, type ReviewPage } from "../../api/client";
import {
  kindOf,
  lineOf,
  openRun,
  safeHttpUrl,
  shortSha,
  snippetOf,
  readableText,
  splitPath,
  useRefreshReview,
  type CommentKind,
} from "../../reviews";
import { ago } from "../../sessions";
import { PencilIcon } from "../icons";
import { Button, LinkButton, StatusPill, TextArea, type StatusTone } from "../ui";
import { AskAgent } from "./AskAgent";
import { CodeSnippet, QuotedCode } from "./CodeSnippet";
import { CodeIcon, LinkIcon } from "./icons";
import { BodyText } from "./ReviewText";

/** The author as a lamp and a word, never a colour alone: who wrote it and how far along it is. */
const AUTHOR: Record<CommentKind, { tone: StatusTone; suffix: string }> = {
  model: { tone: "review", suffix: "" },
  yours: { tone: "idle", suffix: "" },
  outdated: { tone: "waiting", suffix: " · outdated" },
  submitted: { tone: "done", suffix: " · submitted" },
};

const EVENT_WORDS = { COMMENT: "comment", REQUEST_CHANGES: "request changes", APPROVE: "approval" } as const;

/**
 * One comment of the review: the author as a lamp and a word (review model, you, outdated,
 * submitted), where it is, the code it points at (the diff's lines, verbatim), its text, and what
 * can be done: edit and discard a draft, jump to its line, ask the agent about it, or open a
 * submitted one on GitHub. Its edge says who wrote it.
 *
 * `inDiff` is the card under its line in the Files changed tab: the code is the line above it,
 * so it is left out, and the way on is asking the agent.
 */
export function ReviewComment({
  taskId,
  comment,
  page,
  number,
  phone,
  inDiff = false,
  onShowInDiff,
  onRemoved,
}: {
  taskId: string;
  comment: Comment;
  page: ReviewPage;
  /** The finding's number, when this is one of the findings in the band. */
  number?: number;
  phone: boolean;
  inDiff?: boolean;
  onShowInDiff?: () => void;
  /** The draft is gone, and so is the card that held the focus: the parent says where it goes. */
  onRemoved: () => void;
}) {
  const refresh = useRefreshReview(taskId);
  const [editing, setEditing] = useState(false);
  const [body, setBody] = useState(comment.body);
  const editButton = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const wasEditing = useRef(false);

  // The text box takes the focus when editing starts; the Edit button gets it back when it ends.
  useEffect(() => {
    if (editing) field.current?.focus();
    else if (wasEditing.current) editButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);

  const save = useMutation({
    mutationFn: () => api.editComment(taskId, comment.comment_id, body),
    onSuccess: async () => {
      await refresh();
      setEditing(false);
    },
  });
  const discard = useMutation({
    mutationFn: () => api.discardComment(taskId, comment.comment_id),
    onSuccess: async () => {
      await refresh();
      onRemoved();
    },
  });

  const kind = kindOf(comment);
  const file = page.files.find((f) => f.path === comment.path);
  const lines = kind === "outdated" || inDiff ? null : snippetOf(file, comment);
  const evidence = comment.evidence?.trim() ?? "";
  // The model's quote is shown when the diff does not already hold it (or cannot show the line).
  const quoteNeeded =
    !inDiff && evidence !== "" && !(lines ?? []).some((line) => line.text.includes(evidence.split("\n")[0].trim()));
  const place = `${readableText(comment.path)}, ${lineOf(comment)}`;
  const review = comment.review_id ? page.reviews.find((r) => r.review_id === comment.review_id) : undefined;
  const reviewUrl = safeHttpUrl(review?.github_url);
  const fresh = comment.run_id !== null && comment.run_id === openRun(page.runs)?.run_id && kind === "model";
  const author = comment.author_kind === "reviewer_model" ? "review model" : "you";
  const label = AUTHOR[kind];
  const editable = comment.state === "draft";
  const size = phone ? "lg" : "sm";

  return (
    <article
      id={`comment-${comment.comment_id}`}
      className="rc-comment"
      data-by={comment.author_kind === "reviewer_model" ? "model" : "you"}
      data-kind={kind}
      tabIndex={-1}
      aria-label={`${author} comment on ${place}`}
    >
      <header className="rc-comment-head">
        {number !== undefined && (
          <span className="rc-num" title={`Finding ${number}`}>
            <span className="visually-hidden">Finding </span>
            {number}
          </span>
        )}
        <StatusPill size="sm" tone={label.tone} label={`${author}${label.suffix}`} />
        <span className="rc-meta">
          {kind === "submitted" && review && `in ${EVENT_WORDS[review.event]} · `}
          {kind === "outdated" && `on ${shortSha(comment.commit_sha)} · never sent · `}
          {kind === "model" || kind === "yours" ? `${fresh ? "new" : "draft"} · ` : null}
          <time dateTime={comment.created_at}>{ago(comment.created_at)} ago</time>
        </span>
        <span className="rc-place" title={readableText(comment.path)}>
          {phone ? lineOf(comment) : `${readableText(splitPath(comment.path).name)}:${comment.line}`}
        </span>
      </header>

      {lines && lines.length > 0 && <CodeSnippet lines={lines} label={`Code at ${place}`} phone={phone} />}
      {quoteNeeded && <QuotedCode text={evidence} label={`Code quoted at ${place}`} phone={phone} />}

      {editing ? (
        <form
          className="rc-edit"
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate();
          }}
        >
          <TextArea
            ref={field}
            label={`Edit comment on ${place}`}
            value={body}
            onChange={setBody}
            rows={4}
            maxLength={10000}
            required
          />
          {save.error && (
            <p role="alert" className="rc-error">
              {save.error.message}
            </p>
          )}
          <div className="rc-actions">
            <Button type="submit" variant="secondary" size={size} loading={save.isPending} aria-disabled={!body.trim() || undefined}>
              Save
            </Button>
            <Button
              variant="ghost"
              size={size}
              onClick={() => {
                setBody(comment.body);
                save.reset();
                setEditing(false);
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <>
          <div className="rc-body">
            <BodyText text={comment.body} />
          </div>
          <div className="rc-actions rc-comment-actions">
            {editable && kind !== "outdated" && (
              <Button
                ref={editButton}
                variant="ghost"
                size={size}
                icon={<PencilIcon />}
                aria-label={`Edit draft on ${place}`}
                onClick={() => {
                  setBody(comment.body);
                  setEditing(true);
                }}
              >
                Edit
              </Button>
            )}
            {editable && (
              <Button
                variant="danger"
                size={size}
                loading={discard.isPending}
                aria-label={`Discard draft on ${place}`}
                onClick={() => discard.mutate()}
              >
                Discard
              </Button>
            )}
            {kind === "submitted" && reviewUrl && (
              <LinkButton href={reviewUrl} target="_blank" variant="ghost" size={size} icon={<LinkIcon />}>
                Open on GitHub
              </LinkButton>
            )}
            {kind === "outdated" && (
              <span className="rc-quiet rc-grow">Its line may hold other code now, so it is never sent.</span>
            )}
            <span className="rc-grow" />
            {inDiff && kind !== "outdated" && (
              <AskAgent
                taskId={taskId}
                files={page.files}
                sessionId={page.consult_session_id}
                target={{ path: comment.path, line: comment.line }}
                variant="ghost"
              />
            )}
            {!inDiff && kind !== "outdated" && onShowInDiff && (
              <Button variant="ghost" size={size} icon={<CodeIcon />} aria-label={`Show ${place} in diff`} onClick={onShowInDiff}>
                {phone ? "In diff" : "Show in diff"}
              </Button>
            )}
          </div>
          {(discard.error ?? save.error) && (
            <p role="alert" className="rc-error">
              {(discard.error ?? save.error)?.message}
            </p>
          )}
        </>
      )}
    </article>
  );
}
