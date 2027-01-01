import type { Project } from "./api/client";
import type { BarSegment } from "./components/ui";
import { STATUS_LABEL, STATUS_ORDER } from "./sessions";

/** The Projects page's filter tabs, kept in the address as `?show=`. */
export const PROJECT_FILTERS = ["all", "waiting", "nokb"] as const;
export type ProjectFilter = (typeof PROJECT_FILTERS)[number];

/** "github.com/northwind-labs/billing-api.git" -> "billing-api": the name a person says. */
export function repoName(remote: string): string {
  const trimmed = remote.replace(/\/+$/, "").replace(/\.git$/, "");
  return trimmed.slice(trimmed.lastIndexOf("/") + 1) || remote;
}

/**
 * "2 repos: billing-api, billing-workers", or null when the line says nothing: no repository, or
 * the only one is named like the project's slug.
 */
export function repoLine(project: Pick<Project, "repos" | "slug">): string | null {
  const names = project.repos.map(repoName);
  if (names.length === 0) return null;
  if (names.length === 1 && names[0] === project.slug) return null;
  return `${names.length} ${names.length === 1 ? "repo" : "repos"}: ${names.join(", ")}`;
}

/** The sessions of one project as the segments of a stacked bar, in the order of the board's. */
export function projectSegments(project: Pick<Project, "sessions_by_status">): BarSegment[] {
  return STATUS_ORDER.map((status) => ({
    label: STATUS_LABEL[status],
    count: project.sessions_by_status[status],
    tone: status,
  }));
}

/** Every session the project has, whatever its status. */
export function sessionTotal(project: Pick<Project, "sessions_by_status">): number {
  return STATUS_ORDER.reduce((sum, status) => sum + project.sessions_by_status[status], 0);
}

/** What needs you first (proposals waiting, most first), then the name. */
export function sortProjects(projects: readonly Project[]): Project[] {
  return [...projects].sort(
    (a, b) =>
      b.pending_proposals - a.pending_proposals ||
      a.name.localeCompare(b.name, "en", { sensitivity: "base" }) ||
      a.slug.localeCompare(b.slug),
  );
}

export function matchesFilter(project: Project, filter: ProjectFilter): boolean {
  if (filter === "waiting") return project.pending_proposals > 0;
  if (filter === "nokb") return project.kb_path === null;
  return true;
}

export function filterCounts(live: readonly Project[]): Record<ProjectFilter, number> {
  return {
    all: live.length,
    waiting: live.filter((p) => matchesFilter(p, "waiting")).length,
    nokb: live.filter((p) => matchesFilter(p, "nokb")).length,
  };
}

export type ProjectsSummary = {
  active: number;
  archived: number;
  sessions: number;
  working: number;
  ready: number;
  waiting: number;
  error: number;
  proposals: number;
  /** ISO time of the oldest proposal that waits in an active project. */
  oldestPending: string | null;
  /** The slugs of the active projects with proposals, most waiting first. */
  withProposals: string[];
};

/** The headline numbers: active projects only count, because an archived ledger waits for nobody. */
export function summarize(projects: readonly Project[]): ProjectsSummary {
  const live = projects.filter((p) => !p.archived_at);
  const waiting = sortProjects(live).filter((p) => p.pending_proposals > 0);
  const oldest = waiting
    .map((p) => p.oldest_pending_at)
    .filter((at): at is string => at !== null)
    .sort((a, b) => Date.parse(a) - Date.parse(b))[0];
  return {
    active: live.length,
    archived: projects.length - live.length,
    sessions: live.reduce((sum, p) => sum + sessionTotal(p), 0),
    working: live.reduce((sum, p) => sum + p.sessions_by_status.working, 0),
    ready: live.reduce((sum, p) => sum + p.sessions_by_status.ready, 0),
    waiting: live.reduce((sum, p) => sum + p.sessions_by_status.waiting, 0),
    error: live.reduce((sum, p) => sum + p.sessions_by_status.error, 0),
    proposals: waiting.reduce((sum, p) => sum + p.pending_proposals, 0),
    oldestPending: oldest ?? null,
    withProposals: waiting.map((p) => p.slug),
  };
}

/** How long something has waited: "45 min", "30 h" (hours up to two days: a day is too coarse for "oldest"), "3 d". */
export function waitLabel(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`;
  if (seconds < 48 * 3600) return `${Math.floor(seconds / 3600)} h`;
  return `${Math.floor(seconds / 86400)} d`;
}

/** A slug suggested by a name: lowercase letters, digits and single dashes, at most 63 characters. */
export function slugify(name: string): string {
  return name
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 63)
    .replace(/-+$/, "");
}

/** The server's rule for a slug (backend `projects.SLUG`). */
export const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{0,62}$/;
