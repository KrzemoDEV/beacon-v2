import { request } from "./client";
import type { components } from "./schema";
import { openSse, postSse } from "./sse";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type AiStatus = components["schemas"]["AiStatus"];
export type Conversation = components["schemas"]["ConversationOut"];
export type ConversationDetail = components["schemas"]["ConversationDetail"];
export type ChatMessage = components["schemas"]["MessageOut"];
/** A turn as its conversation describes it; `OpenTurn` is the shorter form in the list. */
export type Turn = components["schemas"]["TurnOut"];
export type OpenTurn = components["schemas"]["OpenTurnOut"];
export type TurnStatus = components["schemas"]["TurnStatus"];
export type Proposal = components["schemas"]["ProposalOut"];
export type ActionNotice = components["schemas"]["ActionNotice"];
export type ActionPolicy = components["schemas"]["ActionPolicyOut"];
export type Policy = ActionPolicy["policy"];
export type AiRole = components["schemas"]["AiRoleOut"];
export type AiRoles = components["schemas"]["AiRolesOut"];
/** A role change: only the fields sent change; `model: null` is back to the default. */
export type AiRoleChange = components["schemas"]["RoleUpdate"];
export type NewAiRole = components["schemas"]["RoleCreate"];

/** The events of one chat turn (`GET .../turns/{turn_id}/stream`), as the server sends them. */
export type TurnEvent =
  | {
      event: "status";
      data: {
        state: "queued" | "thinking" | "loading_model" | "offline" | "unconfigured";
        detail: string | null;
      };
    }
  | { event: "delta"; data: { text: string } }
  | { event: "tool_call"; data: { id: string; name: string; args_preview: string } }
  | { event: "tool_result"; data: { id: string; name: string; ok: boolean; preview: string } }
  | { event: "proposal"; data: Proposal }
  | {
      event: "done";
      data: { message_id: string; model: string; usage: Record<string, number | null> };
    }
  | {
      event: "error";
      data: {
        kind: "ai_failed" | "budget" | "loop_limit" | "turn_timeout" | "cancelled" | "interrupted";
        detail: string;
      };
    };

const base = "/api/chat/conversations";
const one = (id: string) => `${base}/${encodeURIComponent(id)}`;

export const chatApi = {
  // `fresh`: ask the endpoint again instead of taking the server's cached answer ("Check again").
  status: (fresh = false) => request<AiStatus>(`/api/ai/status${fresh ? "?fresh=true" : ""}`),
  conversations: () => request<Conversation[]>(base),
  conversation: (id: string) => request<ConversationDetail>(one(id)),
  create: (body: { title?: string; model?: string | null } = {}) =>
    request<Conversation>(base, { method: "POST", body: JSON.stringify(body) }),
  // Only the fields present change; `model: null` goes back to the default.
  update: (id: string, body: { title?: string; model?: string | null }) =>
    request<Conversation>(one(id), { method: "PATCH", body: JSON.stringify(body) }),
  archive: (id: string) => request<void>(one(id), { method: "DELETE" }),
  /**
   * Send a message. The server queues the turn that answers it before its first event, and from then
   * on the turn needs no reader: leave after that event and watch the turn with `follow`, as any
   * other tab does.
   */
  send: async (id: string, content: string) => {
    const controller = new AbortController();
    try {
      const events = postSse(`${one(id)}/messages`, { content }, controller.signal);
      const first = (await events.next()).value as TurnEvent | undefined;
      if (first?.event === "status" && first.data.state === "unconfigured") {
        throw new Error("AI is not configured");
      }
    } finally {
      controller.abort();
    }
  },
  /** A turn's events after `lastEventId` (null: from its first), then the live ones; null when it has ended and nothing is left. */
  follow: (id: string, turnId: string, lastEventId: string | null, signal: AbortSignal) =>
    openSse(`${one(id)}/turns/${encodeURIComponent(turnId)}/stream`, lastEventId, signal),
  /** End a turn: a queued one at once, a running one within about a second. */
  stop: (id: string, turnId: string) =>
    request<Turn>(`${one(id)}/turns/${encodeURIComponent(turnId)}/stop`, { method: "POST" }),
  /** Run a pending proposal as the operator (409 once it is no longer pending). */
  approve: (proposalId: string) =>
    request<Proposal>(`/api/proposals/${encodeURIComponent(proposalId)}/approve`, {
      method: "POST",
    }),
  reject: (proposalId: string) =>
    request<Proposal>(`/api/proposals/${encodeURIComponent(proposalId)}/reject`, {
      method: "POST",
    }),
  aiRoles: () => request<AiRoles>("/api/settings/ai-roles"),
  createAiRole: (role: NewAiRole) =>
    request<AiRoles>("/api/settings/ai-roles", { method: "POST", body: JSON.stringify(role) }),
  changeAiRole: (roleId: string, change: AiRoleChange) =>
    request<AiRoles>(`/api/settings/ai-roles/${encodeURIComponent(roleId)}`, {
      method: "PATCH",
      body: JSON.stringify(change),
    }),
  deleteAiRole: (roleId: string) =>
    request<void>(`/api/settings/ai-roles/${encodeURIComponent(roleId)}`, { method: "DELETE" }),
  policies: () => request<ActionPolicy[]>("/api/settings/action-policies"),
  setPolicy: (action: string, policy: Policy) =>
    request<ActionPolicy>(`/api/settings/action-policies/${encodeURIComponent(action)}`, {
      method: "PUT",
      body: JSON.stringify({ policy }),
    }),
};
