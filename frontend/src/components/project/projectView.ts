import type { Block } from "../../eventText";
import type { ReviewItem } from "../../api/ledger";

/** "5 min", "30 min", "2 h", "1 day": a staleness threshold in the unit that reads best. */
export function formatStale(seconds: number): string {
  if (seconds % 86_400 === 0) return `${seconds / 86_400} ${seconds === 86_400 ? "day" : "days"}`;
  if (seconds % 3_600 === 0) return `${seconds / 3_600} h`;
  return `${Math.round(seconds / 60)} min`;
}

/** What a project's staleness threshold says: its own, or "30 min (Beacon default)". */
export function staleLabel(own: number | null, serverDefault: number): string {
  return own === null ? `${formatStale(serverDefault)} (Beacon default)` : formatStale(own);
}

/** The thresholds the edit form offers, in seconds: five minutes to a day. */
export const STALE_CHOICES: readonly number[] = [300, 900, 1_800, 3_600, 7_200, 21_600, 86_400];

/** The number of bullet or numbered items in rendered guidelines: the "3" of "REVIEW GUIDELINES · 3". */
export function guidelineCount(blocks: readonly Block[]): number {
  return blocks.reduce((sum, block) => sum + (block.kind === "list" ? block.items.length : 0), 0);
}

/**
 * The sentence under "2 proposals wait for you": which subject each proposal would replace or
 * start, then what a verdict does. Subjects are agent-written, so this is text only.
 */
export function proposalSummary(items: readonly ReviewItem[]): string {
  const shown = items.slice(0, 3).map((item) =>
    item.accepted ? `${item.subject} would replace #${item.accepted.seq}` : `${item.subject} is a new ${item.proposal.type}`,
  );
  const more = items.length - shown.length;
  const named = shown.join("; ") + (more > 0 ? `; and ${more} more` : "");
  return `${named ? `${named}. ` : ""}Either verdict appends an entry; nothing is edited.`;
}

/** "41 days ago", "3 hours ago": the long form for a fact row (the header uses the short one). */
export function longAgo(iso: string, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.round((now - Date.parse(iso)) / 1000));
  const unit = (n: number, name: string) => `${n} ${name}${n === 1 ? "" : "s"} ago`;
  if (seconds < 60) return "just now";
  if (seconds < 3_600) return unit(Math.floor(seconds / 60), "minute");
  if (seconds < 86_400) return unit(Math.floor(seconds / 3_600), "hour");
  return unit(Math.floor(seconds / 86_400), "day");
}
