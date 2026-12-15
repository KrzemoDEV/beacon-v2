import { useLayoutEffect, type RefObject } from "react";
import { Link } from "react-router";
import type { Assignment, SessionSummary, TaskStatus, TaskSummary } from "../../api/client";
import { HELD, complexityTone, countdown, leaseFraction, priorityLevel, shortId, statusLabel, taskRef } from "../../tasks";
import { FolderIcon, PulseIcon, SparkleIcon } from "../icons";
import { sessionPath } from "../sessions/SessionBits";
import { StatusPill, Tag, taskTone } from "../ui";
import { FlagIcon, PullRequestIcon } from "./icons";

/** A task's status as a pill: the lamp and the word, never the colour alone. */
export function TaskPill({ status, size = "md" }: { status: TaskStatus; size?: "md" | "sm" }) {
  return <StatusPill tone={taskTone(status)} label={statusLabel(status)} size={size} />;
}

/** The short reference of a task ("t-4f1c9d"): the full ID is in its menu's Copy ID. */
export function TaskRef({ taskId }: { taskId: string }) {
  return (
    <span className="tk-ref" title={taskId}>
      {taskRef(taskId)}
    </span>
  );
}

type Tagged = Pick<
  TaskSummary,
  | "status"
  | "project_id"
  | "spec_complexity"
  | "spec_status"
  | "priority"
  | "attempts"
  | "max_attempts"
  | "pr_number"
  | "pr_state"
  | "created_by_kind"
  | "created_by_id"
>;

/**
 * The small facts under a task's title: project, spec complexity, priority (P0 to P3), attempts,
 * the pull request, and who made it when a session did. A hue only when it means something: P2 and
 * the last attempt but one amber, the last attempt and P3 red, an open PR blue, a merged one green.
 */
export function TaskTags({ task, slug }: { task: Tagged; slug: string | undefined }) {
  const level = priorityLevel(task.priority);
  // Finished work is not scheduled any more: no priority, and the spec only when there was one.
  const open = task.status === "queued" || HELD.has(task.status) || task.status === "review";
  // The attempt count is news while the task is waiting or running, or once a second one was needed.
  const showAttempts = task.status === "queued" || HELD.has(task.status) || task.attempts > 1;
  const lastAttempt = task.attempts >= task.max_attempts;
  const nextToLast = task.attempts > 0 && task.attempts === task.max_attempts - 1;
  return (
    <div className="tk-tags">
      {slug && (
        <Tag icon={<FolderIcon />} title={slug}>
          {slug}
        </Tag>
      )}
      {(open || task.spec_complexity !== null || task.spec_status !== null) && (
        <SpecTag complexity={task.spec_complexity} status={task.spec_status} />
      )}
      {open && (
        <Tag mono tone={level === 3 ? "error" : level === 2 ? "waiting" : "neutral"}>
          P{level}
        </Tag>
      )}
      {showAttempts && (
        <Tag icon={<FlagIcon />} tone={lastAttempt ? "error" : nextToLast ? "waiting" : "neutral"}>
          attempt {task.attempts}/{task.max_attempts}
        </Tag>
      )}
      {task.pr_number !== null && (
        <Tag icon={<PullRequestIcon />} tone={task.pr_state === "merged" ? "done" : task.pr_state === "open" ? "working" : "neutral"}>
          PR #{task.pr_number}
          {task.pr_state ? ` ${task.pr_state}` : ""}
        </Tag>
      )}
      {task.created_by_kind === "session" && (
        <Tag icon={<PulseIcon />} mono title={task.created_by_id}>
          from {shortId(task.created_by_id)}
        </Tag>
      )}
    </div>
  );
}

/** `spec · M`, or what is going on with the spec when there is none yet. */
export function SpecTag({ complexity, status }: { complexity: TaskSummary["spec_complexity"]; status: TaskSummary["spec_status"] }) {
  if (complexity) {
    return (
      <Tag icon={<SparkleIcon />} tone={complexityTone(complexity)}>
        spec · {complexity}
      </Tag>
    );
  }
  if (status === "queued" || status === "running") {
    return (
      <Tag icon={<SparkleIcon />} tone="working">
        spec · writing
      </Tag>
    );
  }
  if (status === "failed") {
    return (
      <Tag icon={<SparkleIcon />} tone="error">
        spec failed
      </Tag>
    );
  }
  return (
    <Tag icon={<SparkleIcon />} title="No execution spec has been written for this task">
      no spec yet
    </Tag>
  );
}

// Under this many seconds the bar turns red: the lease is about to run out.
const LOW_SECONDS = 300;

/**
 * The lease a session holds on a task: how much of it has gone (every event the session sends pushes
 * the end on), when it runs out if the session says nothing, and the session that holds it with its
 * own status, which is never merged with the task's.
 *
 * `now` comes from the page's one clock, so every bar ticks together.
 */
export function LeaseBar({
  lease,
  session,
  now,
  linkSession = false,
}: {
  lease: Assignment;
  session: SessionSummary | undefined;
  now: number;
  /** The session's ID is a link to its page (the task's page; on a card the title is the link). */
  linkSession?: boolean;
}) {
  const expiresAt = lease.lease_expires_at;
  const secondsLeft = expiresAt === null ? null : (Date.parse(expiresAt) - now) / 1000;
  const left = leaseFraction(lease, session?.last_event_received_at, now);
  const id = shortId(lease.session_id);
  return (
    <div className="tk-lease" role="group" aria-label="Lease">
      <div className="tk-lease-head">
        <span className="tk-kicker">Lease</span>
        {expiresAt !== null && secondsLeft !== null && (
          <span className="tk-lease-ends">
            {secondsLeft <= 0 ? (
              <b>expired</b>
            ) : (
              <>
                ends in <b>{countdown(expiresAt, now)}</b> if quiet
              </>
            )}
          </span>
        )}
      </div>
      {left !== null && (
        // The words above say the same thing; the bar is only a glance.
        <span className="tk-meter" aria-hidden="true" data-low={(secondsLeft !== null && secondsLeft < LOW_SECONDS) || undefined}>
          <i style={{ width: `${Math.round((1 - left) * 100)}%` }} />
        </span>
      )}
      <div className="tk-lease-session">
        {/* The session's own status, apart from the task's: the two never merge. */}
        {session ? <StatusPill tone={session.status} size="sm" /> : <StatusPill tone="idle" label="unknown" size="sm" />}
        {session?.stale && <StatusPill tone="stale" label="stale" size="sm" />}
        {linkSession ? (
          <Link className="tk-mono-link" to={sessionPath(lease.session_id)} title={lease.session_id}>
            {id}
          </Link>
        ) : (
          <span className="tk-mono" title={lease.session_id}>
            {id}
          </span>
        )}
        <span className="tk-lease-machine">{lease.machine}</span>
      </div>
    </div>
  );
}

/**
 * A button that leaves the page with the thing it acts on (Assign: the card moves to Active) would
 * drop the focus to the top of the page. When it goes while it has the focus, move it to the nearest
 * place that is still there (`data-focus-home`: the card, the lane), or the page's main area.
 */
export function useKeepFocusWhenRemoved(element: RefObject<HTMLElement | null>) {
  useLayoutEffect(() => {
    const node = element.current;
    return () => {
      // Still in the page here: the cleanup runs as the node is being taken out.
      if (!node || document.activeElement !== node) return;
      const homes: HTMLElement[] = [];
      for (
        let home = node.closest<HTMLElement>("[data-focus-home]");
        home;
        home = home.parentElement?.closest<HTMLElement>("[data-focus-home]") ?? null
      ) {
        homes.push(home);
      }
      queueMicrotask(() => {
        const target = homes.find((home) => home.isConnected) ?? document.querySelector<HTMLElement>("main");
        target?.focus();
      });
    };
  }, [element]);
}
