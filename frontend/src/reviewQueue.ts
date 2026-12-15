import type { Project } from "./api/client";
import type { ReviewItem } from "./api/ledger";
import type { SelectItem, StatusTone } from "./components/ui";

/** The address value of "every project": no `?project=` at all. */
export const ALL_PROJECTS = "";

/** The lamp of a proposal's confidence; a free-form or missing value has none. */
export function confidenceTone(confidence: string | null): StatusTone | null {
  switch (confidence?.toLowerCase()) {
    case "high":
      return "done";
    case "medium":
      return "waiting";
    case "low":
      return "error";
    default:
      return null;
  }
}

/** The proposals of one project, or all of them. */
export function inProject(items: readonly ReviewItem[], slug: string): ReviewItem[] {
  return slug === ALL_PROJECTS ? [...items] : items.filter((item) => item.project === slug);
}

export function countByProject(items: readonly ReviewItem[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const item of items) counts.set(item.project, (counts.get(item.project) ?? 0) + 1);
  return counts;
}

/**
 * The project filter's options: "All projects" first, then the projects with proposals (most
 * first), then the rest A-Z. A slug in the address that no project has (an old link) is still an
 * option, so the control says what it filters by.
 */
export function projectOptions(
  items: readonly ReviewItem[],
  projects: readonly Project[],
  chosen: string,
): SelectItem[] {
  const counts = countByProject(items);
  const known = new Set(projects.map((p) => p.slug));
  // A project that only the queue knows (the list is still loading) is named by its slug.
  const all: { slug: string; name: string | null; archived: boolean }[] = [
    ...projects.map((p) => ({ slug: p.slug, name: p.name, archived: p.archived_at !== null })),
    ...[...counts.keys(), ...(chosen !== ALL_PROJECTS ? [chosen] : [])]
      .filter((slug, i, list) => !known.has(slug) && list.indexOf(slug) === i)
      .map((slug) => ({ slug, name: null, archived: false })),
  ];
  const item = (p: (typeof all)[number], group: string): SelectItem => {
    const count = counts.get(p.slug) ?? 0;
    const meta = [p.name && p.name !== p.slug ? p.name : null, p.archived ? "archived" : null]
      .filter(Boolean)
      .join(" · ");
    return { value: p.slug, label: p.slug, group, ...(meta ? { meta } : {}), ...(count > 0 ? { count } : {}) };
  };
  const waiting = all
    .filter((p) => counts.has(p.slug))
    .sort((a, b) => (counts.get(b.slug) ?? 0) - (counts.get(a.slug) ?? 0) || a.slug.localeCompare(b.slug));
  const rest = all.filter((p) => !counts.has(p.slug)).sort((a, b) => a.slug.localeCompare(b.slug));
  return [
    { value: ALL_PROJECTS, label: "All projects", meta: "every project", count: items.length || undefined },
    ...waiting.map((p) => item(p, "With proposals")),
    ...rest.map((p) => item(p, "Nothing waiting · A–Z")),
  ];
}

/** "projects/billing-api/adr/ADR-003-rounding.md" -> "ADR-003"; any other path stays whole. */
export function adrName(ref: string): string {
  return /ADR-\d+/i.exec(ref.slice(ref.lastIndexOf("/") + 1))?.[0].toUpperCase() ?? ref;
}
