import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { llmApi, type LlmWindow } from "./api/llm";

// Everything under ["llm"]. Nothing here is fed by the live stream: Phoenix is
// polled only when the tab opens or "Refresh" is pressed.
export const llmKey = ["llm"] as const;
export const llmStatusKey = ["llm", "status"] as const;
export const llmSummaryKey = (window: LlmWindow) => ["llm", "summary", window] as const;
export const llmCallsKey = ["llm", "calls"] as const;
export const llmCallKey = (spanId: string) => ["llm", "call", spanId] as const;

/** The windows of the tiles, with how the page words them. */
export const LLM_WINDOWS: readonly {
  value: LlmWindow;
  /** In the Select. */
  label: string;
  /** After a tile's number ("214 in 24 h"). */
  unit: string;
  /** In a sentence ("... in the last 24 hours"). */
  phrase: string;
}[] = [
  { value: "1h", label: "Last 1 h", unit: "in 1 h", phrase: "in the last hour" },
  { value: "24h", label: "Last 24 h", unit: "in 24 h", phrase: "in the last 24 hours" },
  { value: "7d", label: "Last 7 d", unit: "in 7 d", phrase: "in the last 7 days" },
];
export const DEFAULT_LLM_WINDOW: LlmWindow = "24h";

export function useLlmStatus() {
  return useQuery({ queryKey: llmStatusKey, queryFn: () => llmApi.status() });
}

/**
 * "Retry": ask again past the server's cache. The answer replaces the cached status (also
 * one that failed), so the page moves on at once; the calls and tiles are read again.
 */
export function useRetryLlmStatus() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: () => llmApi.status(true),
    onSuccess: (status) => {
      queryClient.setQueryData(llmStatusKey, status);
      void queryClient.invalidateQueries({ queryKey: llmCallsKey });
      void queryClient.invalidateQueries({ queryKey: ["llm", "summary"] });
    },
  });
}

/** The tiles of one window: totals over every call in it, not only the ones on screen. */
export function useLlmSummary(window: LlmWindow) {
  return useQuery({ queryKey: llmSummaryKey(window), queryFn: () => llmApi.summary(window) });
}

/** The traced calls, newest first, one page per "Load older". */
export function useLlmCalls() {
  return useInfiniteQuery({
    queryKey: llmCallsKey,
    // `pageParam` is the previous page's cursor; undefined for the newest page.
    queryFn: ({ pageParam }) => llmApi.calls(pageParam),
    initialPageParam: undefined as string | undefined,
    // The server says when there is nothing older (no cursor).
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
}

/**
 * One call with its prompt and answer. A finished call does not change, so it
 * stays cached for the session: closing a call and opening it again is free.
 */
export function useLlmCall(spanId: string) {
  return useQuery({
    queryKey: llmCallKey(spanId),
    queryFn: () => llmApi.call(spanId),
    staleTime: Infinity,
  });
}

/** "Refresh": read the status, the tiles and the newest calls again. */
export function useRefreshLlm() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: llmStatusKey }),
      queryClient.invalidateQueries({ queryKey: ["llm", "summary"] }),
      queryClient.invalidateQueries({ queryKey: llmCallsKey }),
    ]);
}
