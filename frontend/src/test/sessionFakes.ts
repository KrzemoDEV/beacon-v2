import type { SessionDetail, SessionEvent, TaskCounts } from "../api/client";
import type { EventPage, SessionStats } from "../api/sessions";
import { session } from "./fakes";

/** The factories of the session pages' tests (what `fakes.ts` has for the rest of the panel). */

const NO_STATUSES = { working: 0, ready: 0, waiting: 0, error: 0, idle: 0, done: 0 };

/** The true counts `/api/sessions/stats` answers; every count zero unless said. */
export function sessionStats(overrides: Partial<SessionStats> = {}): SessionStats {
  return {
    alerting: 0,
    oldest_alert_at: null,
    stale: 0,
    by_status: NO_STATUSES,
    by_project: [],
    by_machine: [],
    ...overrides,
  };
}

/** `/api/tasks/counts`: every count zero unless said. */
export function taskCounts(by_status: Partial<TaskCounts["by_status"]> = {}): TaskCounts {
  return {
    by_project: [],
    by_status: {
      assigned: 0,
      blocked: 0,
      cancelled: 0,
      done: 0,
      failed: 0,
      in_progress: 0,
      queued: 0,
      review: 0,
      ...by_status,
    },
  };
}

/** A session as its own page reads it: the list's fields plus its recent events and counts. */
export function sessionDetail(overrides: Partial<SessionDetail> = {}): SessionDetail {
  return {
    ...session(),
    question: null,
    recent_events: [],
    event_count: 0,
    turn_count: 0,
    tmux_session: null,
    ...overrides,
  };
}

/** One event of a session. `at` is when it was received; events are listed newest first. */
export function sessionEvent(
  id: string,
  hook: string,
  message: string | null,
  overrides: Partial<SessionEvent> = {},
): SessionEvent {
  const at = overrides.received_at ?? "2026-11-21T12:00:00Z";
  return {
    event_id: id,
    hook_event_name: hook,
    message,
    status: "working",
    turn_index: null,
    result: null,
    event_at: at,
    received_at: at,
    ...overrides,
  };
}

/** One page of `/api/sessions/{id}/events`. */
export function eventPage(events: SessionEvent[], next_cursor: string | null = null): EventPage {
  return { events, next_cursor };
}
