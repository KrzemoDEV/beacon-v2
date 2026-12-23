import { type QueryClient, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "./api/client";
import { chatApi, type ActionNotice, type OpenTurn, type Turn } from "./api/chat";
import { ago } from "./sessions";

// Everything under ["chat"]: a `chat` or `proposal` frame from the global
// stream ("this conversation changed") invalidates the lot.
export const chatKey = ["chat"] as const;
export const conversationsKey = ["chat", "conversations"] as const;
export const conversationKey = (id: string) => ["chat", "conversation", id] as const;
export const aiStatusKey = ["chat", "ai-status"] as const;
export const policiesKey = ["chat", "action-policies"] as const;

export function useAiStatus() {
  // The server caches reachability for 15 s; re-asking every 30 s keeps the
  // "offline" banner honest without a click.
  return useQuery({ queryKey: aiStatusKey, queryFn: () => chatApi.status(), refetchInterval: 30_000 });
}

/** Settings' "Check again": ask the endpoint now and put the answer in the status the page shows. */
export function useCheckAiAgain() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => chatApi.status(true),
    onSuccess: (status) => queryClient.setQueryData(aiStatusKey, status),
  });
}

export const aiRolesKey = ["chat", "ai-roles"] as const;

export function useAiRoles() {
  return useQuery({ queryKey: aiRolesKey, queryFn: chatApi.aiRoles });
}

/** Roles decide the chat's default model too, so a change refreshes everything under ["chat"]. */
export function useAiRoleMutation<V>(run: (variables: V) => Promise<unknown>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSettled: () => queryClient.invalidateQueries({ queryKey: chatKey }),
  });
}

export function useActionPolicies() {
  return useQuery({ queryKey: policiesKey, queryFn: chatApi.policies });
}

export function useConversations() {
  return useQuery({ queryKey: conversationsKey, queryFn: chatApi.conversations });
}

/**
 * One conversation. A turn is watched through its own stream (`useTurn`), and a `chat` frame says
 * when to read the conversation again. While a turn is open it is also read every 10 s, as a safety
 * net for a frame that did not arrive.
 */
export function useConversation(id: string | undefined) {
  return useQuery({
    queryKey: conversationKey(id ?? ""),
    queryFn: () => chatApi.conversation(id!),
    enabled: id !== undefined,
    refetchInterval: (query) => (query.state.data?.answering ? 10_000 : false),
  });
}

/**
 * Read a conversation again and wait for the answer: after a message was sent, a turn ended or was
 * stopped. A read already on its way may be older than that, so it is dropped. Never throws: a
 * failed read is shown by `useConversation`.
 */
export async function rereadConversation(queryClient: QueryClient, id: string): Promise<void> {
  void queryClient.invalidateQueries({ queryKey: conversationsKey });
  await queryClient.cancelQueries({ queryKey: conversationKey(id) });
  await queryClient.prefetchQuery({
    queryKey: conversationKey(id),
    queryFn: () => chatApi.conversation(id),
    staleTime: 0,
  });
}

/** Pick the model of a conversation; `null` goes back to the server's default. */
export function useSetConversationModel(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (model: string | null) => chatApi.update(id, { model }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: chatKey }),
  });
}

export function useRenameConversation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (title: string) => chatApi.update(id, { title }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: chatKey }),
  });
}

/** Archiving takes the conversation off the list; its proposals stay in the audit log. */
export function useArchiveConversation(id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => chatApi.archive(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: chatKey }),
  });
}

// --- Pure helpers (tested in chat.test.ts) -----------------------------------

// The panel's text is English; en-GB writes "27 Nov, 14:31" with a 24-hour
// clock, which is how the chat shows times.
const LOCALE = "en-GB";
const clock = new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit" });
const dayMonth = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short" });
const dayMonthYear = new Intl.DateTimeFormat(LOCALE, {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const weekday = new Intl.DateTimeFormat(LOCALE, { weekday: "short" });

function sameDay(a: Date, b: Date): boolean {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

/** "14:31" today, "27 Nov, 14:31" another day, "27 Nov 2025, 14:31" another year. */
export function shortTime(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  if (sameDay(at, now)) return clock.format(at);
  const day = at.getFullYear() === now.getFullYear() ? dayMonth : dayMonthYear;
  return `${day.format(at)}, ${clock.format(at)}`;
}

/**
 * How long ago a conversation last moved, for the list: "now", "5 min",
 * "14:31" (today), "yesterday", "Mon" (this week), "27 Nov", "27 Nov 2025".
 */
export function listAge(iso: string, now: Date = new Date()): string {
  const at = new Date(iso);
  const minutes = Math.floor((now.getTime() - at.getTime()) / 60_000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  if (sameDay(at, now)) return clock.format(at);
  const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
  if (sameDay(at, yesterday)) return "yesterday";
  if (minutes < 6 * 24 * 60) return weekday.format(at);
  return (at.getFullYear() === now.getFullYear() ? dayMonth : dayMonthYear).format(at);
}

/** "7c1e…d2": enough of an id to tell rows apart; the whole id goes in a title. */
export function shortId(id: string): string {
  return id.length > 10 ? `${id.slice(0, 4)}…${id.slice(-2)}` : id;
}

/**
 * The first line of a stored tool result that is data, for the collapsed
 * row: the untrusted-data note and the fence markers are skipped.
 */
export function toolPreview(text: string | null | undefined): string {
  const lines = (text ?? "").split("\n");
  const line =
    lines.find((l) => l.trim() && !l.startsWith("The block below") && !l.startsWith("<<<")) ??
    "";
  return line.length > 100 ? `${line.slice(0, 99)}…` : line;
}

/** A stored tool result is an error when the server wrote `{"error": ...}`. */
export function toolFailed(text: string | null | undefined): boolean {
  return (text ?? "").startsWith('{"error"');
}

// --- The conversation list ---------------------------------------------------------------------

/** The list's two groups: what moved today, and the rest. Each keeps the order it came in (newest first). */
export function groupConversations<T extends { updated_at: string }>(
  list: T[],
  now: Date = new Date(),
): { label: "Today" | "Earlier"; items: T[] }[] {
  const today = list.filter((c) => sameDay(new Date(c.updated_at), now));
  const earlier = list.filter((c) => !sameDay(new Date(c.updated_at), now));
  return [
    { label: "Today" as const, items: today },
    { label: "Earlier" as const, items: earlier },
  ].filter((group) => group.items.length > 0);
}

// --- Proposals ---------------------------------------------------------------------------------

/**
 * What a card shows as the proposal's status. The server marks a proposal `expired` only when
 * its sweep runs, so a pending one whose time has passed is shown as expired at once: its
 * Approve would be refused anyway.
 */
export function proposalState(p: { status: string; expires_at: string }, now: number): string {
  return p.status === "pending" && Date.parse(p.expires_at) <= now ? "expired" : p.status;
}

/** "in under a minute", "in 50 min", "in 2 h": how far off a time is. */
export function relativeFuture(iso: string, now: number = Date.now()): string {
  const minutes = (Date.parse(iso) - now) / 60_000;
  if (minutes < 1) return "in under a minute";
  if (minutes < 60) return `in ${Math.round(minutes)} min`;
  return `in ${Math.round(minutes / 60)} h`;
}

/** How long a proposal waited for a decision: "30 min", "1 h". */
export function waited(createdIso: string, expiresIso: string): string {
  const minutes = Math.round((Date.parse(expiresIso) - Date.parse(createdIso)) / 60_000);
  return minutes < 60 ? `${Math.max(minutes, 1)} min` : `${Math.round(minutes / 60)} h`;
}

/** The one line a lost Approve / Reject race gets (the 409's code), or null for any other failure. */
export function decisionNote(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  if (error.code === "proposal_expired") return "It expired before you decided; nothing ran.";
  if (error.code === "proposal_not_pending") {
    return "It was decided already, here or in another tab; the card shows how.";
  }
  return null;
}

type NoticeTone = "done" | "error" | "idle" | "working";

/** "task 7c1e…d2", "machine mac-mini": what the action touched, by Beacon's own id. */
function targetText(target: ActionNotice["target"]): string {
  if (!target) return "";
  const id = target.kind === "machine" ? target.id : shortId(target.id);
  return ` (${target.kind} ${id})`;
}

/** "(not managed)": a stable code from Beacon or the machine's agent, as words. */
function codeText(code: string | null): string {
  return code ? ` (${code.replace(/_/g, " ")})` : "";
}

/**
 * Beacon writes a line into the conversation when a proposal is decided or a machine finishes it.
 * Its text is addressed to the model; the log draws a quiet notice from the fields Beacon stored
 * with it (`notice`), never from the text, so words someone else wrote can never look like one.
 * A line stored before those fields existed gets a neutral notice that claims nothing.
 */
export function describeNotice(notice: ActionNotice | null): { tone: NoticeTone; text: string } {
  if (!notice) return { tone: "idle", text: "A proposal changed; its card shows how." };
  const { action, outcome } = notice;
  const target = targetText(notice.target);
  const code = codeText(notice.error_code);
  switch (outcome) {
    case "executed":
      return { tone: "done", text: `${action} ran${target}.` };
    case "sent":
      return { tone: "working", text: `${action} sent to the machine's agent${target}.` };
    case "rejected":
      return { tone: "idle", text: `Rejected ${action}: nothing ran.` };
    case "refused":
      return { tone: "error", text: `${action} was refused${code}: nothing ran.` };
    case "failed":
      return { tone: "error", text: `${action} failed${code}.` };
    case "expired":
      return { tone: "idle", text: `${action} expired before the machine's agent ran it.` };
  }
}

// --- Turns -------------------------------------------------------------------------------------

/** "1st", "2nd", "3rd", "4th", "11th", "21st". */
export function ordinal(n: number): string {
  const teen = n % 100 >= 11 && n % 100 <= 13;
  const suffix = teen ? "th" : (["th", "st", "nd", "rd"][n % 10] ?? "th");
  return `${n}${suffix}`;
}

/** "answering · 6 min": what happens and for how long, once that is a minute or more. */
export function withDuration(word: string, startedAt: string | null, now: number): string {
  if (startedAt === null || now - Date.parse(startedAt) < 60_000) return word;
  return `${word} · ${ago(startedAt, now)}`;
}

/** The list's line for a conversation with an open turn: "running · 6 min", "queued · 1st in line". */
export function openTurnLine(turn: OpenTurn, now: number): string {
  if (turn.status !== "queued") return withDuration("running", turn.started_at, now);
  return turn.queue_position === null ? "queued" : `queued · ${ordinal(turn.queue_position)} in line`;
}

/**
 * How a turn that was cut short ended, as a quiet line under what it wrote. Null for one that
 * finished, is open, or failed: a failure of the model is a callout, shown when it happens.
 */
export function turnEnding(turn: Turn): { tone: NoticeTone; text: string; at: string } | null {
  const at = turn.finished_at ?? turn.created_at;
  if (turn.status === "cancelled") return { tone: "idle", text: "You stopped this answer.", at };
  if (turn.status === "interrupted") {
    const text =
      turn.started_at === null && turn.error
        ? `${turn.error}.`
        : "The worker restarted before the answer was finished. Nothing was repeated; ask again to continue.";
    return { tone: "error", text, at };
  }
  if (turn.error_kind === "turn_timeout") {
    const after = turn.started_at ? ` after ${ago(turn.started_at, Date.parse(at))}` : "";
    return { tone: "error", text: `Stopped${after}, the longest a turn may run.`, at };
  }
  return null;
}

// --- Messages ----------------------------------------------------------------------------------

/** "4.2k in / 162 out", or null when the server did not count (a user message, an old one). */
export function tokenSummary(prompt: number | null, completion: number | null): string | null {
  if (prompt === null && completion === null) return null;
  const short = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
  return `${short(prompt ?? 0)} in / ${short(completion ?? 0)} out`;
}

/** "transcript" for a result fenced `<<<UNTRUSTED:transcript:7f3a1c>>>`: where the text came from. */
export function fenceSource(text: string | null | undefined): string | null {
  return /<<<UNTRUSTED:([\w-]+):/.exec(text ?? "")?.[1] ?? null;
}

/**
 * Whether a phone cuts an answer after a few lines ("Show the whole answer"). About what fits in
 * the cut (6 lines of 40 characters or so); measuring the box would need the layout, which a
 * test and the first paint do not have.
 */
export function isLongAnswer(text: string): boolean {
  return text.length > 320 || text.split("\n").length > 6;
}

/**
 * A stored tool message as its collapsed line: the preview and outcome the server saved, or, for a
 * message saved before it did, what can be read from the result itself.
 */
export function toolLine(message: {
  preview: string | null;
  tool_ok: boolean | null;
  content: string | null;
}): { preview: string; ok: boolean } {
  return {
    preview: message.preview ?? toolPreview(message.content),
    ok: message.tool_ok ?? !toolFailed(message.content),
  };
}
