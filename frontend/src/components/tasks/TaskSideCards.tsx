import { useMutation } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { Link } from "react-router";
import { api, type Assignment, type Grant, type SessionSummary, type TaskDetail } from "../../api/client";
import { safeHttpUrl } from "../../reviews";
import { ago } from "../../sessions";
import { briefArrives, countdown, shortId, taskRef, useRefreshTasks, waitingOn } from "../../tasks";
import { specSentLine } from "../../taskSpecs";
import { useIsMobile } from "../../useIsMobile";
import { BanIcon, CheckIcon, ClockIcon, LockIcon, PulseIcon } from "../icons";
import { sessionPath } from "../sessions/SessionBits";
import { BranchIcon } from "../sessions/icons";
import {
  Button,
  EmptyState,
  FactList,
  FactRow,
  LinkButton,
  ResponsiveOverlay,
  Select,
  StatusPill,
  Tag,
  type StatusTone,
} from "../ui";
import { judgePath } from "./TaskCard";
import { HistoryIcon, PullRequestIcon } from "./icons";
import { LeaseBar } from "./TaskBits";
import { WaitsFor } from "./WaitsFor";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";
import { TaskSection } from "./TaskSection";

/**
 * Who holds the task, in the side column: the lease (when it runs out if the session says nothing),
 * whether the brief has reached the session and in what form the spec went, Open session and Release.
 * A queued task says what it waits for instead.
 */
export function HeldCard({
  task,
  session,
  now,
  flat,
}: {
  task: TaskDetail;
  session: SessionSummary | undefined;
  now: number;
  flat: boolean;
}) {
  const titleId = useId();
  const lease = task.assignment;
  const start = task.last_start;
  if (!lease) {
    if (task.status !== "queued") return null;
    if (task.pending_start) {
      return (
        <TaskSection id={titleId} tone="working" icon={<PulseIcon />} title="Starting a session" caption={`On ${task.pending_start.machine}`} flat={flat}>
          <p className="tk-side-text" role="status">
            Starting a session on {task.pending_start.machine}&hellip; The task goes to it, with its brief, when it first reports.
          </p>
        </TaskSection>
      );
    }
    const waiting = waitingOn(task);
    if (waiting.length > 0) {
      return (
        <TaskSection
          id={titleId}
          tone="idle"
          icon={<PulseIcon />}
          title="Not assigned"
          caption={waiting.length === 1 ? "Waits for another task" : "Waits for other tasks"}
          flat={flat}
        >
          <WaitsFor waiting={waiting} show="status" />
        </TaskSection>
      );
    }
    return (
      <TaskSection id={titleId} tone="idle" icon={<PulseIcon />} title="Not assigned" caption="Waiting for a session" flat={flat}>
        <p className="tk-side-text">
          {task.machine || task.project_id ? "It goes to a live session " : "It goes to any live session"}
          {task.machine && `on ${task.machine}`}
          {task.machine && task.project_id && " "}
          {task.project_id && "in its project"}
          {(task.machine || task.project_id) && "."} Assign it from the header, or a session can take it with its own tools.
        </p>
        {start?.failed_at && (
          <p className="tk-note">
            <BanIcon />
            <span>
              The session started on {start.machine} <time dateTime={start.failed_at}>{ago(start.failed_at, now)} ago</time> did not
              take it: {start.error ?? start.outcome}.
            </span>
          </p>
        )}
      </TaskSection>
    );
  }
  const sent = specSentLine(lease.spec_sent);
  return (
    <TaskSection id={titleId} tone="working" icon={<PulseIcon />} title="Held by a session" caption="The lease runs out unless the session reports" flat={flat} className="tk-held">
      <LeaseBar lease={lease} session={session} now={now} linkSession />
      {lease.delivered_at ? (
        <p className="tk-note">
          <CheckIcon />
          <span>
            Brief delivered <time dateTime={lease.delivered_at}>{ago(lease.delivered_at, now)} ago</time> · the session reports while it works
          </span>
        </p>
      ) : (
        <p className="tk-note">
          <ClockIcon />
          <span>Brief not delivered yet: it reaches the session {briefArrives(session)}.</span>
        </p>
      )}
      {sent && <p className="tk-side-text">{sent}</p>}
      {start?.session_id === lease.session_id && start.prompt_sent === false && (
        <p className="tk-note">
          <ClockIcon />
          <span>A dialog was open in the new terminal, so the kickoff prompt was not typed: answer it there, then tell the session to start.</span>
        </p>
      )}
      <div className="tk-side-actions">
        <LinkButton to={sessionPath(lease.session_id)} icon={<PulseIcon />} size={flat ? "lg" : "md"}>
          Open session
        </LinkButton>
        <ReleaseTask task={task} />
      </div>
    </TaskSection>
  );
}

/** Release: the session stops holding the task and it goes back to the queue. Confirmed in a popover or sheet. */
function ReleaseTask({ task }: { task: TaskDetail }) {
  const phone = useIsMobile();
  const refresh = useRefreshTasks();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  const release = useMutation({
    mutationFn: () => api.releaseTask(task.task_id),
    onSuccess: refresh,
  });
  return (
    <ResponsiveOverlay
      title={`Release ${taskRef(task.task_id)}?`}
      width={360}
      onOpenChange={(open) => {
        if (!open) release.reset();
      }}
      trigger={(props) => (
        <Button {...props} ref={button} variant="danger" size={phone ? "lg" : "md"}>
          Release…
        </Button>
      )}
    >
      {({ close }) => (
        <div className="tk-confirm">
          <p>
            The session stops holding this task and it goes back to the queue for the next session. Work the session has done stays on
            its branch.
          </p>
          {release.error && (
            <p role="alert" className="tk-error">
              {release.error.message}
            </p>
          )}
          <div className="tk-confirm-actions">
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              loading={release.isPending}
              onClick={() => release.mutate(undefined, { onSuccess: close })}
            >
              Release the task
            </Button>
            <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
              Keep it held
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}

// Under this much of its time a grant's bar turns amber.
const LOW_SHARE = 0.3;

/**
 * The tools this task's session may use without asking, each with the time it has left and where it
 * came from, and "Allow for a while" for one more. Revoking is confirmed; grants need
 * BEACON_PERMISSIONS_ENABLED on the server (the refusal says so).
 */
export function GrantsCard({ task, now, flat }: { task: TaskDetail; now: number; flat: boolean }) {
  const titleId = useId();
  const refresh = useRefreshTasks();
  const phone = useIsMobile();
  const tools = task.permitted_tools ?? [];
  const [tool, setTool] = useState<string | null>(null);
  const chosen = tool !== null && tools.includes(tool) ? tool : (tools[0] ?? "");
  const grant = useMutation({
    mutationFn: () => api.grantTool(task.task_id, chosen),
    onSuccess: refresh,
  });
  if (!task.assignment || tools.length === 0) return null;

  return (
    <TaskSection
      id={titleId}
      tone="done"
      icon={<LockIcon />}
      title="Tool grants"
      caption="Allowed without asking while the session holds the task"
      end={<span className="tk-count">{task.grants.length}</span>}
      flat={flat}
      className="tk-grants"
    >
      {task.grants.length === 0 ? (
        <EmptyState size="sm" title="No live grants">
          The session asks before using any tool.
        </EmptyState>
      ) : (
        <ul className="tk-grant-list" data-focus-home tabIndex={-1}>
          {task.grants.map((g) => (
            <GrantRow key={g.grant_id} grant={g} taskId={task.task_id} now={now} />
          ))}
        </ul>
      )}
      <form
        className="tk-allow"
        onSubmit={(event) => {
          event.preventDefault();
          if (!grant.isPending) grant.mutate();
        }}
      >
        <span className="tk-allow-label">Allow for a while</span>
        <div className="tk-allow-row">
          <Select label="Tool" value={chosen} onChange={setTool} options={tools.map((t) => ({ value: t, label: t }))} block />
          <Button type="submit" size={phone ? "lg" : "md"} loading={grant.isPending}>
            Allow
          </Button>
        </div>
        <span className="tk-field-hint">Lets the session&rsquo;s next requests for this tool through, not a prompt already on its screen.</span>
      </form>
      {grant.error && (
        <p role="alert" className="tk-error">
          {grant.error.message}
        </p>
      )}
    </TaskSection>
  );
}

function GrantRow({ grant, taskId, now }: { grant: Grant; taskId: string; now: number }) {
  const phone = useIsMobile();
  const refresh = useRefreshTasks();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  const revoke = useMutation({
    mutationFn: () => api.revokeGrant(taskId, grant.grant_id),
    onSuccess: refresh,
  });
  const total = Date.parse(grant.expires_at) - Date.parse(grant.granted_at);
  const left = Date.parse(grant.expires_at) - now;
  const share = total > 0 ? Math.min(1, Math.max(0, left / total)) : 0;
  return (
    <li className="tk-grant">
      <span className="tk-tool">{grant.tool}</span>
      <div className="tk-grant-text">
        <span className="tk-grant-left">{countdown(grant.expires_at, now)} left</span>
        <span className="tk-meter" aria-hidden="true" data-low={share < LOW_SHARE || undefined} data-tone="done">
          <i style={{ width: `${Math.round(share * 100)}%` }} />
        </span>
        <span className="tk-grant-source">{grant.reason === "assignment" ? "made at assign" : "answered by you"}</span>
      </div>
      <ResponsiveOverlay
        title={`Revoke ${grant.tool}?`}
        width={340}
        onOpenChange={(open) => {
          if (!open) revoke.reset();
        }}
        trigger={(props) => (
          <Button {...props} ref={button} variant="ghost" size={phone ? "lg" : "sm"} aria-label={`Revoke ${grant.tool}`}>
            Revoke
          </Button>
        )}
      >
        {({ close }) => (
          <div className="tk-confirm">
            <p>The session&rsquo;s next requests for {grant.tool} ask again, as if it had never been allowed.</p>
            {revoke.error && (
              <p role="alert" className="tk-error">
                {revoke.error.message}
              </p>
            )}
            <div className="tk-confirm-actions">
              <Button
                variant="destructive"
                size={phone ? "lg" : "md"}
                icon={<BanIcon />}
                loading={revoke.isPending}
                onClick={() => revoke.mutate(undefined, { onSuccess: close })}
              >
                Revoke {grant.tool}
              </Button>
              <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
                Keep it
              </Button>
            </div>
          </div>
        )}
      </ResponsiveOverlay>
    </li>
  );
}

/** The task's branch and pull request, and the way into the code review. */
export function BranchCard({ task, flat }: { task: TaskDetail; flat: boolean }) {
  const titleId = useId();
  if (!task.work_branch) return null;
  const href = safeHttpUrl(task.pr_url);
  return (
    <TaskSection id={titleId} tone="waiting" icon={<BranchIcon />} title="Branch and pull request" flat={flat} className="tk-branch">
      <FactList>
        {task.repo && <FactRow label="Repository" mono value={task.repo} />}
        <FactRow label="Branch" mono value={`${task.base_branch ?? "main"} → ${task.work_branch}`} />
        <FactRow
          label="Pull request"
          value={
            task.pr_number === null ? (
              "none yet"
            ) : (
              <span className="tk-pr">
                {href ? (
                  <a href={href} target="_blank" rel="noopener noreferrer">
                    PR #{task.pr_number}
                  </a>
                ) : (
                  `PR #${task.pr_number}`
                )}
                {task.pr_state && (
                  <Tag icon={<PullRequestIcon />} tone={task.pr_state === "merged" ? "done" : task.pr_state === "open" ? "working" : "neutral"}>
                    {task.pr_state}
                  </Tag>
                )}
              </span>
            )
          }
        />
      </FactList>
      {task.pull_id !== null && (
        <div className="tk-side-actions">
          <LinkButton to={judgePath(task)} size={flat ? "lg" : "md"} icon={<PullRequestIcon />}>
            Review
          </LinkButton>
        </div>
      )}
    </TaskSection>
  );
}

// How an attempt ended, as the lamp of its pill: a live one is working, a lost one waits for you.
const OUTCOME_TONE: Record<string, StatusTone> = {
  done: "done",
  review: "review",
  failed: "error",
  lease_expired: "waiting",
  session_ended: "waiting",
  undelivered: "waiting",
  released: "idle",
};

/** Every session that held the task, newest first: where it ran and how each attempt ended. */
export function AttemptsCard({ task, attempts, now, flat }: { task: TaskDetail; attempts: Assignment[]; now: number; flat: boolean }) {
  const titleId = useId();
  if (attempts.length === 0) return null;
  return (
    <TaskSection
      id={titleId}
      tone="tasks"
      icon={<HistoryIcon />}
      title="Attempts"
      caption={`${task.attempts} of ${task.max_attempts} used`}
      end={<span className="tk-count">{attempts.length}</span>}
      flat={flat}
      className="tk-attempts"
    >
      <ol className="tk-attempt-list">
        {attempts.map((a) => {
          const outcome = a.outcome ?? "live";
          return (
            <li key={a.assignment_id} className="tk-attempt">
              <StatusPill tone={a.outcome === null ? "working" : (OUTCOME_TONE[a.outcome] ?? "idle")} label={outcome.replace("_", " ")} size="sm" />
              <Link className="tk-mono-link" to={sessionPath(a.session_id)} title={a.session_id}>
                {shortId(a.session_id)}
              </Link>
              <span className="tk-attempt-meta">
                {a.machine} ·{" "}
                {a.released_at ? (
                  <>
                    <time dateTime={a.released_at}>{ago(a.released_at, now)} ago</time>
                    {a.outcome ? `, ${a.outcome.replaceAll("_", " ")}` : ""}
                  </>
                ) : (
                  <>
                    claimed <time dateTime={a.claimed_at}>{ago(a.claimed_at, now)} ago</time>
                  </>
                )}
              </span>
            </li>
          );
        })}
      </ol>
    </TaskSection>
  );
}
