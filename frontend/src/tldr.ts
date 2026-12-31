import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, useSyncExternalStore } from "react";
import { ApiError } from "./api/client";
import type { AdrDraftContent } from "./api/kb";
import type { SpecOut } from "./api/tasks";
import { tldrApi, type Tldr, type TldrKind } from "./api/tldrs";

// One summary lives under ["tldr", id]. A `tldr` frame invalidates the one it names. A frame about a
// text (a task, a spec, a pull request, the ledger, an ADR draft) invalidates them all, because the
// summary on screen may be out of date now; only an open one is read again.
export const tldrsKey = ["tldr"] as const;
export const tldrKey = (id: string) => ["tldr", id] as const;

/** A shorter text is read as fast as its summary: no button. */
export const MIN_SOURCE_CHARS = 800;

/** While one is being written the page also asks now and then: a missed frame must not leave it waiting. */
const OPEN_REFRESH_MS = 5_000;

export const isWriting = (tldr: Pick<Tldr, "status">) => tldr.status === "queued" || tldr.status === "running";

/**
 * The summary of one text, from the first click on. Nothing is read before it: a list of cards must
 * not ask for a summary each. Hiding keeps it, so showing it again only reads it.
 */
export function useTldr(kind: TldrKind, ref: string) {
  const queryClient = useQueryClient();
  const [id, setId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const read = useQuery({
    queryKey: tldrKey(id ?? ""),
    queryFn: () => tldrApi.get(id ?? ""),
    enabled: id !== null && open,
    refetchInterval: (query) => (query.state.data && isWriting(query.state.data) ? OPEN_REFRESH_MS : false),
  });
  const ask = useMutation({
    mutationFn: () => tldrApi.ask(kind, ref),
    onSuccess: async (tldr) => {
      const queryKey = tldrKey(tldr.tldr_id);
      // A read that began before the answer would put the older state back.
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData(queryKey, tldr);
      setId(tldr.tldr_id);
    },
  });
  // 404: the text is gone, or no longer one a model may read, and its summary with it.
  const gone = read.error instanceof ApiError && read.error.status === 404;
  const upToDate = read.data?.status === "done" && !read.data.stale;
  return {
    open,
    tldr: gone ? null : (read.data ?? null),
    asking: ask.isPending,
    /** Why there is no summary, or no newer one. A refusal is over once an up-to-date one is here (another tab asked). */
    error: gone ? read.error : upToDate ? null : ask.error,
    show: () => {
      setOpen(true);
      if (id === null && !ask.isPending) ask.mutate();
    },
    hide: () => setOpen(false),
    ask: () => {
      if (!ask.isPending) ask.mutate();
    },
  };
}

/** Why a summary was not started, as a sentence for the reader. */
export function tldrRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "ai_off") return "AI is off, so no summary can be written.";
    if (error.code === "tldr_rate_limited") return "Too many summaries this hour. Try again later.";
    if (error.status === 404) return "There is no text to summarize here any more.";
  }
  return error instanceof Error ? error.message : "The request failed.";
}

// --- the language ------------------------------------------------------------------------

export type TldrLanguage = "pl" | "en";

const LANGUAGE_STORAGE = "beacon.tldr.language";

function firstLanguage(): TldrLanguage {
  try {
    const stored = localStorage.getItem(LANGUAGE_STORAGE);
    if (stored === "pl" || stored === "en") return stored;
  } catch {
    // Storage is blocked: the choice lasts until the page is reloaded.
  }
  return navigator.language.toLowerCase().startsWith("pl") ? "pl" : "en";
}

let chosen: TldrLanguage | null = null;
const listeners = new Set<() => void>();

/** Every summary on the page changes with it, and the next visit starts with it. */
export function setTldrLanguage(language: TldrLanguage) {
  chosen = language;
  try {
    localStorage.setItem(LANGUAGE_STORAGE, language);
  } catch {
    // See firstLanguage.
  }
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export const useTldrLanguage = (): TldrLanguage => useSyncExternalStore(subscribe, () => (chosen ??= firstLanguage()));

// --- how long a text is --------------------------------------------------------------------

/** The characters of a text that is kept in several fields. */
export const charsOf = (...texts: (string | null | undefined)[]): number =>
  texts.reduce((sum, text) => sum + (text?.length ?? 0), 0);

export const specChars = (spec: SpecOut): number =>
  charsOf(spec.complexity_reason, ...spec.approach, ...spec.tests, ...spec.risks, ...spec.open_questions);

export const adrChars = (draft: AdrDraftContent): number =>
  charsOf(
    draft.title,
    draft.context,
    ...draft.options.flatMap((option) => [option.name, ...option.pros, ...option.cons]),
    draft.decision,
    ...draft.consequences.positive,
    ...draft.consequences.negative,
    ...draft.open_questions,
  );
