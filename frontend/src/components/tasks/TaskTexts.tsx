import { useId, useMemo, useState } from "react";
import type { TaskDetail } from "../../api/client";
import { parseMarkdown } from "../../eventText";
import { Markdown, RawText, isLongProse } from "../Markdown";
import { AlertIcon, CheckIcon, FileIcon, XIcon } from "../icons";
import { Button } from "../ui";
import { TaskSection } from "./TaskSection";
import { useIsMobile } from "../../useIsMobile";

const PHONE_BRIEF_LINES = 6;
const PHONE_BRIEF_CHARS = 360;

/**
 * Untrusted text (a brief a session wrote, a result): the panel's own Markdown (code, lists, tables,
 * never a link or markup). With `clamp` a long text is cut with a fade and a button that opens the
 * whole of it, as the phone's brief is; the original text is one click away under Show raw text.
 */
function TextBlock({ text, clamp, more, raw = false, short = false }: { text: string; clamp: boolean; more: string; raw?: boolean; short?: boolean }) {
  const id = useId();
  const phone = useIsMobile();
  const [whole, setWhole] = useState(false);
  const blocks = useMemo(() => parseMarkdown(text, { headings: true }), [text]);
  const lines = text.split("\n").length;
  // A phone's brief is cut sooner than a result: a few lines tell what the task is, the rest is one tap away.
  const long = clamp && (short ? lines > PHONE_BRIEF_LINES || text.length > PHONE_BRIEF_CHARS : isLongProse(lines, text.length));
  return (
    <div className="tk-text">
      <div id={id} className="tk-prose" data-clamped={(long && !whole) || undefined}>
        <Markdown blocks={blocks} />
      </div>
      {long && (
        <Button variant="link" size={phone ? "lg" : "sm"} aria-expanded={whole} aria-controls={id} onClick={() => setWhole(!whole)}>
          {whole ? "Show less" : more}
        </Button>
      )}
      {raw && <RawText text={text} />}
    </div>
  );
}

/** What the person who made the task wrote for the session, in Markdown (cut on a phone, as drawn). */
export function BriefCard({ task, flat }: { task: TaskDetail; flat: boolean }) {
  const titleId = useId();
  const phone = useIsMobile();
  const author = task.created_by_kind === "human" ? "you" : task.created_by_kind === "session" ? "a session" : task.created_by_kind;
  return (
    <TaskSection id={titleId} tone="tasks" icon={<FileIcon />} title="Brief" caption={`Written by ${author} · Markdown`} flat={flat} className="tk-brief">
      <TextBlock text={task.brief} clamp={phone} short more="Show the whole brief" />
    </TaskSection>
  );
}

/** What the session (or the person who moved the task) said when the work ended: first on the page once there is one. */
export function ResultCard({ task, flat }: { task: TaskDetail; flat: boolean }) {
  const titleId = useId();
  const result = task.result?.trim();
  if (!result) return null;
  const tone = task.status === "failed" ? "error" : task.status === "blocked" ? "waiting" : task.status === "review" ? "review" : "done";
  return (
    <TaskSection
      id={titleId}
      tone={tone}
      icon={task.status === "failed" ? <XIcon /> : task.status === "blocked" ? <AlertIcon /> : task.status === "review" ? <FileIcon /> : <CheckIcon />}
      title="Result"
      caption="Written by the session or a human; shown as Markdown"
      flat={flat}
      className="tk-result"
    >
      <TextBlock text={task.result ?? ""} clamp raw more="Show more" />
    </TaskSection>
  );
}
