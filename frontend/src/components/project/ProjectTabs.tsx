import { useIsMobile } from "../../useIsMobile";
import { UnderlineTabs, type UnderlineItem } from "../ui";

/** The seven tabs of a project, in order. The open one is in the address (`?tab=ledger`); Overview has none. */
export const PROJECT_TABS = [
  { key: "overview", label: "Overview" },
  { key: "ledger", label: "Ledger" },
  { key: "current", label: "Current" },
  { key: "review", label: "Review" },
  { key: "digest", label: "Digest" },
  { key: "kb", label: "KB" },
  { key: "knowledge", label: "Knowledge" },
] as const;

export type ProjectTab = (typeof PROJECT_TABS)[number]["key"];

/** The tab an address asks for; a stale or edited link opens Overview. */
export function tabFromParam(raw: string | null): ProjectTab {
  return PROJECT_TABS.find((tab) => tab.key === raw)?.key ?? "overview";
}

/**
 * The page tabs, underlined, as links that change only the query string: a tab opens with Back and
 * Forward, survives a reload, and can be linked to. The Review tab shows how many proposals wait, in
 * the signal colour. On a phone the strip is full width and scrolls sideways.
 */
export function ProjectTabs({ current, waiting }: { current: ProjectTab; waiting: number }) {
  const phone = useIsMobile();
  const items: UnderlineItem[] = PROJECT_TABS.map((tab) => ({
    key: tab.key,
    label: tab.label,
    // Another tab starts without the filters of this one.
    to: { search: tab.key === "overview" ? "" : `?tab=${tab.key}` },
    ...(tab.key === "review" ? { count: waiting, tone: "accent" as const } : {}),
  }));
  return <UnderlineTabs label="Project sections" items={items} current={current} phone={phone} />;
}
