import type { SessionStatus } from "../api/client";
import { StatusPill as Pill } from "./ui";

/**
 * A session's status as a lamp plus its word. The session statuses are tones of the
 * `ui` pill under the same names; a task status goes through `taskTone` instead.
 */
export function StatusPill({ status }: { status: SessionStatus }) {
  return <Pill tone={status} />;
}
