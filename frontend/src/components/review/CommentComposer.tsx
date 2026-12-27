import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type CommentSide, type ReviewFile, type ReviewPage } from "../../api/client";
import { useRefreshReview } from "../../reviews";
import { Button, TextArea } from "../ui";
import { AskAgent } from "./AskAgent";

/** A line of the diff a comment goes to: the side of the diff and the number on that side. */
export type LineTarget = { side: CommentSide; no: number };

export const describeLine = ({ side, no }: LineTarget) => `${side === "LEFT" ? "old line" : "line"} ${no}`;

/**
 * The box under a line where a draft is written. Saving keeps a draft, nothing goes to GitHub until
 * the verdict is submitted. Asking the agent about the same line is one button away, since the
 * question is often what comes first.
 */
export function CommentComposer({
  pullId,
  file,
  target,
  page,
  phone,
  onClose,
}: {
  pullId: string;
  file: ReviewFile;
  target: LineTarget;
  page: ReviewPage;
  phone: boolean;
  onClose: () => void;
}) {
  const refresh = useRefreshReview(pullId);
  const [body, setBody] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  const size = phone ? "lg" : "sm";

  useEffect(() => field.current?.focus(), []);

  const save = useMutation({
    mutationFn: () => api.addComment(pullId, { path: file.path, line: target.no, side: target.side, body }),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });

  return (
    <form
      className="rc-composer"
      aria-label={`Draft comment on ${describeLine(target)}`}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <TextArea
        ref={field}
        label={`Your comment on ${describeLine(target)}`}
        value={body}
        onChange={setBody}
        rows={3}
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
          Save draft
        </Button>
        <Button variant="ghost" size={size} onClick={onClose}>
          Cancel
        </Button>
        <span className="rc-grow" />
        <AskAgent
          page={page}
          target={{ path: file.path, line: target.no }}
          label="Ask the agent instead"
        />
      </div>
    </form>
  );
}
