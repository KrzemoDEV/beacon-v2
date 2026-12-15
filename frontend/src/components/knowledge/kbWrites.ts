import type { KbWrite } from "../../api/kb";
import { ago } from "../../sessions";
import type { Tone } from "../ui";

/** The lamp and the word of a page Beacon writes: the state is never colour alone. */
export function writeLamp(state: string): { tone: Tone | "stale"; word: string } {
  switch (state) {
    case "ok":
      return { tone: "done", word: "ok" };
    case "conflict":
      return { tone: "waiting", word: "conflict" };
    case "error":
      return { tone: "error", word: "error" };
    case "detached":
      return { tone: "stale", word: "detached" };
    // Final daily logs: nothing to do, quieter than "ok".
    case "frozen":
      return { tone: "idle", word: "frozen" };
    // A state this panel does not know yet is shown as the server sent it.
    default:
      return { tone: "idle", word: state };
  }
}

/** "DAILY · 12 DEC" or "DIGEST": what the page is, as the small caps line above its path. */
export function writeKind(write: KbWrite): string {
  if (!write.day) return write.kind.toUpperCase();
  // `day` is a calendar date; reading it as UTC keeps it from sliding to the day before.
  const date = new Date(`${write.day}T00:00:00Z`);
  const label = date.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
  return `${write.kind.toUpperCase()} · ${label.toUpperCase()}`;
}

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** What the last render left out of the page, when it left something out. */
function leftOut(write: KbWrite): string[] {
  const parts: string[] = [];
  if (write.private_left_out > 0) {
    parts.push(`${plural(write.private_left_out, "private entry", "private entries")} withheld`);
  }
  if (write.withheld_count > 0) {
    parts.push(`${plural(write.withheld_count, "entry", "entries")} withheld (possible secret)`);
  }
  return parts;
}

/** The sentence under a page's path: what happened to it and what Beacon does about it. */
export function writeSentence(write: KbWrite, now: number = Date.now()): string {
  const since = (iso: string | null) => (iso ? `${ago(iso, now)} ago` : null);
  const wrote = since(write.written_at);
  switch (write.state) {
    case "conflict": {
      const who = write.conflict_reason === "deleted" ? "Deleted" : "Edited";
      const when = since(write.edited_at);
      const first = when ? `${who} by someone else ${when}` : `${who} by someone else`;
      const after = wrote ? `, after Beacon wrote it ${wrote}` : " since Beacon wrote it";
      return `${first}${after}. Beacon stopped writing it.`;
    }
    case "error":
      return [write.last_error ?? "The last write failed", wrote ? `written ${wrote}` : "never written"].join(" · ");
    case "detached": {
      const when = since(write.state_changed_at);
      return `Left to its editor${when ? ` ${when}` : ""}; Beacon does not write it`;
    }
    case "frozen":
      return "Final: Beacon no longer touches this log.";
    default:
      return [wrote ? `Written ${wrote}` : "Not written yet", ...leftOut(write)].join(" · ");
  }
}

/** "1 conflict, 1 error" for the card's caption; empty when every page is fine. */
export function writeProblems(writes: readonly KbWrite[]): string {
  const count = (state: string) => writes.filter((write) => write.state === state).length;
  return [
    [count("conflict"), "conflict", "conflicts"],
    [count("error"), "error", "errors"],
  ]
    .filter(([n]) => n !== 0)
    .map(([n, one, many]) => plural(n as number, one as string, many as string))
    .join(", ");
}

/** The pages that need a human: a conflict or an error stops Beacon writing. */
export function needsAttention(writes: readonly KbWrite[]): KbWrite[] {
  return writes.filter((write) => write.state === "conflict" || write.state === "error");
}

/**
 * A link into the KB's viewer, only when the address the operator configured is http(s): the
 * path comes from the KB, so it is encoded per segment and never decides the scheme.
 */
export function safeKbHref(browseUrl: string | null, path: string): string | null {
  if (!browseUrl || !/^https?:\/\//i.test(browseUrl)) return null;
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return `${browseUrl.replace(/\/+$/, "")}/${encoded}`;
}
