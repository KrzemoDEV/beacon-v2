import { request } from "./client";
import type { components } from "./schema";
import { postSse } from "./sse";

// Types generated from the backend's OpenAPI schema (`npm run api:types`).
export type AiStatus = components["schemas"]["AiStatus"];
export type Conversation = components["schemas"]["ConversationOut"];
export type ConversationDetail = components["schemas"]["ConversationDetail"];
export type ChatMessage = components["schemas"]["MessageOut"];
export type Proposal = components["schemas"]["ProposalOut"];
export type ActionNotice = components["schemas"]["ActionNotice"];
export type ActionPolicy = components["schemas"]["ActionPolicyOut"];
export type Policy = ActionPolicy["policy"];
export type AiRole = components["schemas"]["AiRoleOut"];
export type AiRoles = components["schemas"]["AiRolesOut"];
/** A role change: only the fields sent change; `model: null` is back to the default. */
export type AiRoleChange = components["schemas"]["RoleUpdate"];
export type NewAiRole = components["schemas"]["RoleCreate"];

/** The events of one chat turn (`POST .../messages`), as the server sends them. */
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
  /** Send a message; the turn's events arrive as they happen. */
  send: (id: string, content: string, signal?: AbortSignal) =>
    postSse(`${one(id)}/messages`, { content }, signal) as AsyncGenerator<TurnEvent>,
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
