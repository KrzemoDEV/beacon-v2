import { request } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type Tldr = components["schemas"]["TldrOut"];
export type TldrKind = components["schemas"]["TldrKind"];
export type TldrText = components["schemas"]["TldrText"];

/** Summaries of long texts (docs/summaries.md). The panel names a text and never sends one. */
export const tldrApi = {
  /** The stored summary when the text is as it was, else one that is being written. */
  ask: (kind: TldrKind, ref: string) =>
    request<Tldr>("/api/tldrs", { method: "POST", body: JSON.stringify({ kind, ref }) }),
  get: (tldrId: string) => request<Tldr>(`/api/tldrs/${encodeURIComponent(tldrId)}`),
};
