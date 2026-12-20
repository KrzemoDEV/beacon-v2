import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import type { SessionSummary, TaskSummary } from "../../api/client";
import { liveQuarantine, useQuarantines } from "../../ledger";
import { useAckSession } from "../../sessionQueries";
import { shortId } from "../../tasks";
import { BoardIcon, CheckIcon, CopyIcon, ShieldIcon } from "../icons";
import { hasControlChars, readable } from "../SafeCopy";
import { QuarantineMenuItem } from "../QuarantineMenuItem";
import { ArchiveMenuItem } from "./ArchiveMenuItem";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";
import { Button, Menu, Tag, type ButtonSize, type ButtonVariant } from "../ui";

/** The page of one session (a row of the monitor opens it). */
export function sessionPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}`;
}

/** "mac-mini · beacon", or just the machine for a session without a project. */
export function whereLabel(session: Pick<SessionSummary, "machine" | "project">): string {
  return session.project ? `${session.machine} \u00b7 ${session.project}` : session.machine;
}

/**
 * The task a session holds, as a link to the task: its short id and its title. The title is task
 * text from a person or an agent: shown as text only.
 */
export function TaskChip({ task }: { task: Pick<TaskSummary, "task_id" | "title"> }) {
  return (
    <Link className="sess-task-chip" to={`/tasks/${encodeURIComponent(task.task_id)}`}>
      <span className="sess-task-chip-icon">
        <BoardIcon />
      </span>
      <span className="sess-task-chip-id">{shortId(task.task_id)}</span>
      <span className="sess-task-chip-title">{task.title}</span>
    </Link>
  );
}

/**
 * Ack silences a session's alert until its next event. `seen` is the timestamp on screen, so the
 * server never silences an event that arrived meanwhile. Each button owns its mutation: busy
 * while its request runs, its error next to it.
 */
export function AckButton({
  session,
  variant = "primary",
  size = "md",
}: {
  session: Pick<SessionSummary, "session_id" | "machine" | "project" | "last_event_received_at">;
  variant?: ButtonVariant;
  size?: ButtonSize;
}) {
  const ack = useAckSession();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <>
      <Button
        ref={button}
        variant={variant}
        size={size}
        icon={<CheckIcon />}
        loading={ack.isPending}
        aria-label={`Ack ${whereLabel(session)}`}
        onClick={() =>
          ack.mutate({ sessionId: session.session_id, seen: session.last_event_received_at })
        }
      >
        Ack
      </Button>
      {ack.error && <span role="alert">{ack.error.message}</span>}
    </>
  );
}

/**
 * Copies a session's ID so it can be pasted into an agent's chat or a terminal. The icon turns
 * into a check for a moment; a browser that refuses the clipboard (plain http) shows the ID to
 * copy by hand.
 */
export function CopyIdButton({
  sessionId,
  where,
  size = "md",
}: {
  sessionId: string;
  where: string;
  size?: ButtonSize;
}) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  useEffect(() => {
    if (state !== "copied") return;
    const timer = window.setTimeout(() => setState("idle"), 2_000);
    return () => window.clearTimeout(timer);
  }, [state]);

  async function copy() {
    if (hasControlChars(sessionId)) {
      setState("failed");
      return;
    }
    try {
      await navigator.clipboard.writeText(sessionId);
      setState("copied");
    } catch {
      setState("failed");
    }
  }

  return (
    <>
      <Button
        variant="ghost"
        size={size}
        iconOnly
        icon={state === "copied" ? <CheckIcon /> : <CopyIcon />}
        aria-label={`Copy ID of ${where}`}
        onClick={() => void copy()}
      />
      {/* Always in the page, so the screen reader announces the text when it appears. */}
      <span role="status" className="visually-hidden">
        {state === "copied" ? "Copied" : ""}
      </span>
      {state === "failed" && (
        <span role="alert" className="sess-copy-failed">
          The browser blocked the clipboard. Copy it by hand: <code>{readable(sessionId)}</code>
        </span>
      )}
    </>
  );
}

/** "ledger quarantined": this session's ledger entries are kept out of digests and search. */
export function QuarantinedTag({ sessionId }: { sessionId: string }) {
  const live = liveQuarantine(useQuarantines().data, "session", sessionId);
  if (!live) return null;
  return (
    <Tag tone="error" icon={<ShieldIcon />}>
      ledger quarantined
    </Tag>
  );
}

/**
 * The ⋯ menu of a session: Archive (or Unarchive), and Quarantine for a session in a project only
 * (its ledger entries live in projects).
 */
export function SessionMenu({
  session,
  size = "md",
}: {
  session: Pick<SessionSummary, "session_id" | "machine" | "project" | "project_id" | "archived_at">;
  size?: "md" | "lg";
}) {
  const where = whereLabel(session);
  return (
    <Menu label={`More actions for ${where}`} size={size}>
      <ArchiveMenuItem sessionId={session.session_id} name={where} archived={session.archived_at !== null} />
      {session.project_id && <QuarantineMenuItem sourceKind="session" sourceId={session.session_id} name={where} />}
    </Menu>
  );
}
