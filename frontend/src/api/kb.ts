import { request } from "./client";
import type { components } from "./schema";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type KbStatus = components["schemas"]["KbStatus"];
export type KbMcpSetup = components["schemas"]["KbMcpSetup"];
export type PathCheck = components["schemas"]["PathCheckOut"];
export type ProjectKb = components["schemas"]["ProjectKb"];
export type KbPage = components["schemas"]["KbPageOut"];
export type KbWrite = components["schemas"]["KbWriteOut"];
export type AdrRequest = components["schemas"]["AdrRequestOut"];
export type AdrPreview = components["schemas"]["AdrPreview"];
export type AdrRequestListItem = components["schemas"]["AdrRequestListItem"];
export type AdrDraftView = components["schemas"]["AdrDraftView"];
export type AdrDraft = components["schemas"]["AdrDraftOut"];
export type AdrDraftContent = components["schemas"]["AdrDraftContent"];
export type AdrOption = components["schemas"]["AdrOption"];
export type AdrSource = components["schemas"]["AdrSource"];
export type AdrGenerate = components["schemas"]["AdrGenerateIn"];
export type KnowledgeOverview = components["schemas"]["KnowledgeOverview"];
export type SharedPage = components["schemas"]["SharedPageOut"];
export type SharedPageText = components["schemas"]["PageOut"];
export type PromptPreview = components["schemas"]["PreviewOut"];
export type ResolveAction = components["schemas"]["ResolveIn"]["action"];
export type KbRefresh = components["schemas"]["KbRefreshOut"];
export type KnowledgeInventory = components["schemas"]["Inventory"];
export type MemoryCount = components["schemas"]["MemoryCountOut"];
export type MemoryKind = MemoryCount["kind"];
export type MemoryPage = components["schemas"]["MemoryPage"];
export type MemoryChunk = components["schemas"]["ChunkSummary"];
export type MemoryExclusion = MemoryChunk["excluded"][number];
export type MemoryChunkDetail = components["schemas"]["ChunkDetail"];
export type MemorySource = components["schemas"]["SourceOut"];
export type MemorySearch = components["schemas"]["MemorySearchOut"];

/** The memory list's filters as the query string carries them (`since`: an ISO time). */
export interface MemoryQuery {
  kinds: readonly MemoryKind[];
  skipped: boolean | null;
  embedded: boolean | null;
  since: string | null;
}

export const kbApi = {
  status: () => request<KbStatus>("/api/kb/status"),
  // null when the KB has no MCP server configured (BEACON_KB_MCP_URL).
  mcpSetup: () => request<KbMcpSetup | null>("/api/kb/mcp-setup"),
  // `slug`: the project being edited, so its own current path is no overlap.
  validate: (path: string, slug?: string) => {
    const query = new URLSearchParams({ path });
    if (slug) query.set("project", slug);
    return request<PathCheck>(`/api/kb/validate?${query}`);
  },
  project: (slug: string) => request<ProjectKb>(`/api/projects/${encodeURIComponent(slug)}/kb`),
  knowledge: (slug: string) =>
    request<KnowledgeOverview>(`/api/projects/${encodeURIComponent(slug)}/knowledge`),
  knowledgePage: (slug: string, path: string) =>
    request<SharedPageText>(
      `/api/projects/${encodeURIComponent(slug)}/knowledge/page?${new URLSearchParams({ path })}`,
    ),
  // A read, sent as POST so the brief stays out of the URL (and the access log).
  previewPrompt: (slug: string, title: string, brief: string) =>
    request<PromptPreview>(`/api/projects/${encodeURIComponent(slug)}/knowledge/preview`, {
      method: "POST",
      body: JSON.stringify({ title, brief }),
    }),
  inventory: (slug: string) =>
    request<KnowledgeInventory>(`/api/projects/${encodeURIComponent(slug)}/knowledge/inventory`),
  // Newest first; `before` is the previous page's `next_before`. Every filter is optional:
  // no kinds means every kind, null means either way.
  memory: (slug: string, filters: MemoryQuery, before?: number) => {
    const query = new URLSearchParams();
    for (const kind of filters.kinds) query.append("kind", kind);
    if (filters.skipped !== null) query.set("skipped", String(filters.skipped));
    if (filters.embedded !== null) query.set("embedded", String(filters.embedded));
    if (filters.since !== null) query.set("since", filters.since);
    if (before !== undefined) query.set("before", String(before));
    const search = query.toString();
    return request<MemoryPage>(
      `/api/projects/${encodeURIComponent(slug)}/knowledge/memory${search ? `?${search}` : ""}`,
    );
  },
  memoryChunk: (slug: string, id: number) =>
    request<MemoryChunkDetail>(`/api/projects/${encodeURIComponent(slug)}/knowledge/memory/${id}`),
  // A read, sent as POST like the preview. No kinds: every kind.
  searchMemory: (slug: string, q: string, kinds: readonly MemoryKind[] | null) =>
    request<MemorySearch>(`/api/projects/${encodeURIComponent(slug)}/knowledge/memory/search`, {
      method: "POST",
      body: JSON.stringify(kinds ? { q, kinds } : { q }),
    }),
  adrPreview: (slug: string, seq: number) =>
    request<AdrPreview>(`/api/projects/${encodeURIComponent(slug)}/decisions/${seq}/adr-preview`),
  resolve: (writeId: number, action: ResolveAction) =>
    request<KbWrite>(`/api/kb/writes/${writeId}/resolve`, {
      method: "POST",
      body: JSON.stringify({ action }),
    }),
  retry: (requestId: number) =>
    request<AdrRequest>(`/api/kb/adr-requests/${requestId}/retry`, {
      method: "POST",
    }),
  // Newest first, active projects only; `states` repeats `?state=`.
  adrRequests: (states: readonly string[]) => {
    const query = new URLSearchParams();
    for (const state of states) query.append("state", state);
    return request<AdrRequestListItem[]>(`/api/kb/adr-requests?${query}`);
  },
  adrDraft: (requestId: number) => request<AdrDraftView>(`/api/kb/adr-requests/${requestId}/draft`),
  // 202: the job is queued; the `adr_draft` frame says when it is done.
  generateAdr: (requestId: number, body: AdrGenerate) =>
    request<AdrDraftView>(`/api/kb/adr-requests/${requestId}/draft`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  saveAdrDraft: (requestId: number, content: AdrDraftContent) =>
    request<AdrDraftView>(`/api/kb/adr-requests/${requestId}/draft`, {
      method: "PUT",
      body: JSON.stringify(content),
    }),
  publishAdr: (requestId: number, fromTemplate: boolean) =>
    request<AdrRequest>(`/api/kb/adr-requests/${requestId}/publish`, {
      method: "POST",
      body: JSON.stringify(fromTemplate ? { from_template: true } : {}),
    }),
  // Pulls the next KB poll forward to now (it reads every linked project's pages).
  refresh: (slug: string) =>
    request<KbRefresh>(`/api/projects/${encodeURIComponent(slug)}/kb/refresh`, { method: "POST" }),
};
