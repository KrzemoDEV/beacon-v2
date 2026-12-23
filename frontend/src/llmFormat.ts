// Pure formatting for the Audit -> LLM calls tab (tested in llmFormat.test.ts).
// Every function takes what the API sent, which may be null, and answers null
// for "nothing to show" so the view draws one muted dash instead of "null".

import type { LlmCall } from "./api/llm";

// The panel's text is English; en-GB writes "27 Nov, 14:31:07" on a 24-hour clock.
const callTime = (timeZone?: string) =>
  new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone,
  });
const localCallTime = callTime();
const count = new Intl.NumberFormat("en-GB");

/**
 * "27 Nov, 14:31:07" in the reader's time zone (seconds, because calls come in
 * bursts). The full ISO stamp goes in the cell's title, so no year is needed.
 */
export function formatCallTime(iso: string, timeZone?: string): string {
  const at = new Date(iso);
  // A malformed stamp must not break the whole table (format() would throw).
  if (Number.isNaN(at.getTime())) return iso;
  return (timeZone ? callTime(timeZone) : localCallTime).format(at);
}

/** "340 ms", "1.2 s", "2 min 5 s". */
export function formatDuration(ms: number | null): string | null {
  if (ms === null) return null;
  const whole = Math.max(0, Math.round(ms));
  if (whole < 1000) return `${whole} ms`;
  const tenths = Math.round(whole / 100);
  if (tenths < 600) return `${(tenths / 10).toFixed(1)} s`;
  const seconds = Math.round(whole / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

/** "1,200 → 85": tokens in, tokens out. One side unknown reads "—" on that side. */
export function formatTokens(
  call: Pick<LlmCall, "prompt_tokens" | "completion_tokens">,
): string | null {
  const { prompt_tokens: input, completion_tokens: output } = call;
  if (input === null && output === null) return null;
  const side = (n: number | null) => (n === null ? "—" : count.format(n));
  return `${side(input)} → ${side(output)}`;
}

/**
 * What a call cost, in US dollars: four decimals under a dollar (most calls cost a fraction of a
 * cent). Null when the trace does not say.
 */
export function formatCost(usd: number | null): string | null {
  if (usd === null) return null;
  if (usd === 0) return "$0";
  if (usd < 0.0001) return "<$0.0001";
  return `$${usd.toFixed(usd < 1 ? 4 : 2)}`;
}

/** The tooltip of the tokens cell: the total the provider reported, when it did. */
export function tokensTitle(call: Pick<LlmCall, "total_tokens">): string | undefined {
  return call.total_tokens === null
    ? undefined
    : `${count.format(call.total_tokens)} tokens in total`;
}

/**
 * The address for an `<a href>`, or null. The URL comes from the server (built
 * from an operator's setting) but is checked here as well: only http(s) may
 * become a link, so a `javascript:` or `data:` value is never clickable.
 */
export function webHref(url: string | null): string | null {
  return url !== null && /^https?:\/\//i.test(url) ? url : null;
}

const clock = (timeZone?: string) =>
  new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone });
const localClock = clock();

/** "14:31" in the reader's time zone, for a row of the list (the full stamp is in its title). */
export function formatClock(iso: string, timeZone?: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return iso;
  return (timeZone ? clock(timeZone) : localClock).format(at);
}

const UNITS = [
  { suffix: "", size: 1 },
  { suffix: "k", size: 1e3 },
  { suffix: "M", size: 1e6 },
  { suffix: "G", size: 1e9 },
] as const;

/** A count in a tile: three significant digits, "4.83k", "41.2k", "128k", "1.84M". */
export function formatCompact(n: number): string {
  // Three digits that round up to 1000 ("999.6k") are the next unit's "1M".
  let unit = 0;
  while (unit < UNITS.length - 1 && Number(Math.abs(n / UNITS[unit].size).toPrecision(3)) >= 1000) unit += 1;
  const { suffix, size } = UNITS[unit];
  // `Number(...)` drops the zeros toPrecision pads: "1.00" is "1".
  return `${Number((n / size).toPrecision(3))}${suffix}`;
}

/** The share of calls that failed, "5.1", with no ".0" on a whole number; null without calls. */
export function formatPercent(part: number, total: number): string | null {
  if (total <= 0) return null;
  return String(Number(((part / total) * 100).toFixed(1)));
}

// The bar's scale: 50 ms is an empty track, 30 s a full one. Log, because a call takes
// anything from 95 ms (an embedding) to half a minute (a timeout): on a line, only the
// slowest would show.
const FASTEST_MS = 50;
const SLOWEST_MS = 30_000;
/** Over this a call is "slow": its bar is amber. */
export const SLOW_MS = 10_000;

/** How much of the track a duration fills, 0 to 1 (nothing recorded: 0). */
export function durationFraction(ms: number | null): number {
  if (ms === null || ms <= FASTEST_MS) return 0;
  if (ms >= SLOWEST_MS) return 1;
  return Math.log(ms / FASTEST_MS) / Math.log(SLOWEST_MS / FASTEST_MS);
}

export type DurationPace = "normal" | "slow" | "error" | "none";

/** What colour the bar is: none without a duration, red for an error, amber over 10 s. */
export function durationPace(call: Pick<LlmCall, "status" | "duration_ms">): DurationPace {
  if (call.duration_ms === null) return "none";
  if (call.status === "error") return "error";
  return call.duration_ms > SLOW_MS ? "slow" : "normal";
}

/** What a message block says about its text: "3 lines" for several, else its length. */
export function messageMeta(text: string): string {
  const lines = text.replace(/\n+$/, "").split("\n").length;
  return lines > 1 ? `${lines} lines` : `${text.trimEnd().length} chars`;
}

/** "4,620 in → 212 out · 4,832 total": the tokens of one call as a sentence; null when none were recorded. */
export function tokensDetail(
  call: Pick<LlmCall, "prompt_tokens" | "completion_tokens" | "total_tokens">,
): string | null {
  const pair = formatTokens(call);
  if (pair === null) return null;
  const [input, output] = pair.split(" → ");
  const total = call.total_tokens === null ? "" : ` · ${count.format(call.total_tokens)} total`;
  return `${input} in → ${output} out${total}`;
}

/** "4,620 tokens in, 212 out": what the arrow of `formatTokens` says to a screen reader. */
export function tokensSpoken(call: Pick<LlmCall, "prompt_tokens" | "completion_tokens">): string {
  const side = (n: number | null) => (n === null ? "unknown" : count.format(n));
  return `${side(call.prompt_tokens)} tokens in, ${side(call.completion_tokens)} out`;
}

/** `head`, an ellipsis and `tail` of a text that is longer than they and the ellipsis together; shorter ones as they are. */
export function middleTruncate(text: string, head: number, tail: number): string {
  return text.length <= head + tail + 1 ? text : `${text.slice(0, head)}…${text.slice(-tail)}`;
}

/**
 * A model's name for a narrow label: as it is when it fits, else the words before the last
 * shortened to four letters ("orchestrator-fast" is "orch-fast", the word that tells the models
 * apart stays whole), else cut in the middle. The full name belongs in the tooltip.
 */
export function shortModelName(name: string, max: number): string {
  if (name.length <= max) return name;
  const words = name.split("-");
  const abbreviated = words.map((word, i) => (i < words.length - 1 ? word.slice(0, 4) : word)).join("-");
  if (abbreviated.length <= max) return abbreviated;
  const tail = 5;
  return middleTruncate(name, max - 1 - tail, tail);
}
