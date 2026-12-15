import { ApiError } from "../../api/client";

/** What a request was, for a failure that did not come from an `ApiError` (it knows its own). */
export type RequestLabel = { method: string; path: string };

/**
 * One line that says what failed, to read and to paste into an issue: "GET /api/sessions · 503
 * Service Unavailable". A request that never got an answer says what the browser said instead
 * ("GET /api/auth/me · TypeError: Failed to fetch").
 */
export function failureLine(error: unknown, request?: RequestLabel): string {
  if (error instanceof ApiError) {
    const method = error.method || request?.method;
    const path = error.path || request?.path;
    // Status 0 is a timeout: there is no status to show, only the sentence.
    const detail =
      error.status > 0 ? `${error.status}${error.statusText ? ` ${error.statusText}` : ""}` : error.message;
    return [method && path ? `${method} ${path}` : null, detail].filter(Boolean).join(" · ");
  }
  const detail = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  return request ? `${request.method} ${request.path} · ${detail}` : detail;
}

/**
 * The same failure as a sentence for the person, above the technical line: "The server answered
 * 503: the database is not reachable." A timeout already is a sentence; a request that got no
 * answer at all says so.
 */
export function failureSentence(error: unknown): string {
  if (!(error instanceof ApiError)) return "The panel could not reach the server.";
  if (error.status === 0) return error.message;
  // A status line with nothing else to say ("HTTP 503") is not repeated after the number.
  const detail = error.message === `HTTP ${error.status}` ? "" : `: ${error.message}`;
  const sentence = `The server answered ${error.status}${detail}`;
  // The server's own words may or may not end in a full stop.
  return /[.!?]$/.test(sentence) ? sentence : `${sentence}.`;
}
