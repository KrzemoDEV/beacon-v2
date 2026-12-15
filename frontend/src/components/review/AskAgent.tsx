import { useMutation } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";
import { api, type ReviewFile } from "../../api/client";
import { readableText, useRefreshReview } from "../../reviews";
import { useIsMobile } from "../../useIsMobile";
import { ChatIcon } from "../icons";
import { sessionPath } from "../sessions/SessionBits";
import { Button, ResponsiveOverlay, Select, TextArea, type ButtonSize, type ButtonVariant } from "../ui";

/** Where the question points: a file, and a line of it when there is one (the old number for a removed line). */
export type AskTarget = { path: string; line: number | null };

/**
 * "Ask the agent": a question about a file (and a line of it) for the session that did the work,
 * sent as an operator reply. A Popover under its button on a desktop, a sheet on a phone. Without
 * a `target` the sheet first asks which file. The answer comes in the session, not here, so what
 * the sheet shows after sending is where it went.
 *
 * `sessionId` is the session that last held the task; without one nobody can be asked and the
 * button says so instead of opening something that cannot work.
 */
export function AskAgent({
  taskId,
  files,
  sessionId,
  target,
  variant = "ghost",
  block = false,
  label = "Ask the agent",
  desktopSize = "sm",
}: {
  taskId: string;
  files: ReviewFile[];
  sessionId: string | null;
  target?: AskTarget;
  variant?: ButtonVariant;
  block?: boolean;
  label?: string;
  /** The desktop size of the button; a phone's is always the 44 px target. */
  desktopSize?: ButtonSize;
}) {
  const phone = useIsMobile();
  const reasonId = useId();
  const size = phone ? "lg" : desktopSize;

  if (sessionId === null) {
    return (
      <>
        <Button variant={variant} size={size} block={block} icon={<ChatIcon />} aria-disabled aria-describedby={reasonId}>
          {label}
        </Button>
        <span id={reasonId} className="visually-hidden">
          No session has held this task yet: there is nobody to ask.
        </span>
      </>
    );
  }

  return (
    <ResponsiveOverlay
      title={target ? `Ask the agent about ${readableText(placeOf(target))}` : "Ask the agent"}
      width={420}
      trigger={(props) => (
        <Button {...props} variant={variant} size={size} block={block} icon={<ChatIcon />}>
          {label}
        </Button>
      )}
    >
      {({ close }) => <Question taskId={taskId} files={files} target={target} onClose={close} />}
    </ResponsiveOverlay>
  );
}

function placeOf({ path, line }: AskTarget): string {
  return line === null ? path : `${path}:${line}`;
}

function Question({
  taskId,
  files,
  target,
  onClose,
}: {
  taskId: string;
  files: ReviewFile[];
  target: AskTarget | undefined;
  onClose: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshReview(taskId);
  const [question, setQuestion] = useState("");
  const [path, setPath] = useState(target?.path ?? files[0]?.path ?? "");
  const send = useMutation({
    mutationFn: () => api.consult(taskId, { path, line: target?.line ?? null, question }),
    onSuccess: refresh,
  });

  if (send.data) {
    return (
      <div className="rc-ask">
        <p role="status" className="rc-ask-note">
          Sent to session <Link to={sessionPath(send.data.session_id)}>{send.data.session_id}</Link>. Its answer
          arrives there.
        </p>
        <div className="rc-actions">
          <Button variant="secondary" size={phone ? "lg" : "md"} onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form
      className="rc-ask"
      onSubmit={(event) => {
        event.preventDefault();
        send.mutate();
      }}
    >
      {target ? (
        <p className="rc-ask-note">
          About <bdi className="rc-mono">{readableText(placeOf(target))}</bdi>
        </p>
      ) : (
        <Select
          label="File"
          value={path}
          onChange={setPath}
          block
          options={files.map((f) => ({ value: f.path, label: readableText(f.path) }))}
        />
      )}
      <TextArea label="Question" value={question} onChange={setQuestion} rows={4} maxLength={4000} required data-autofocus />
      {send.error && (
        <p role="alert" className="rc-error">
          {send.error.message}
        </p>
      )}
      <div className="rc-actions">
        <Button
          type="submit"
          variant="secondary"
          size={phone ? "lg" : "md"}
          loading={send.isPending}
          aria-disabled={!question.trim() || path === "" || undefined}
        >
          Send question
        </Button>
        <Button variant="ghost" size={phone ? "lg" : "md"} onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
