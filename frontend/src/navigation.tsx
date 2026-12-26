import type { ComponentType } from "react";
import {
  BoardIcon,
  ChatIcon,
  CheckSquareIcon,
  FolderIcon,
  ListIcon,
  MonitorIcon,
  PulseIcon,
  SlidersIcon,
} from "./components/icons";
import { PullRequestIcon } from "./components/review/icons";
import type { Tone } from "./components/ui";

/** A page of the panel. `tone` is its section hue, shown only while it is the current page. */
export type NavEntry = { to: string; label: string; icon: ComponentType; tone: Tone };

/**
 * The panel's pages, in their groups: the sidebar, the phone's bars and the page header's kicker
 * are read from this. Sessions, Tasks, Machines, Projects and Chat have a section hue; Review is
 * the signal; Pull requests, Audit and Settings stay neutral (guide: "Section hues").
 */
export const NAV: { group: string; items: NavEntry[] }[] = [
  {
    group: "Monitor",
    items: [
      { to: "/sessions", label: "Sessions", icon: PulseIcon, tone: "sessions" },
      { to: "/tasks", label: "Tasks", icon: BoardIcon, tone: "tasks" },
      { to: "/pulls", label: "Pull requests", icon: PullRequestIcon, tone: "neutral" },
      { to: "/machines", label: "Machines", icon: MonitorIcon, tone: "machines" },
      { to: "/projects", label: "Projects", icon: FolderIcon, tone: "projects" },
    ],
  },
  {
    group: "Orchestrate",
    items: [
      { to: "/chat", label: "Chat", icon: ChatIcon, tone: "chat" },
      { to: "/review", label: "Review", icon: CheckSquareIcon, tone: "accent" },
    ],
  },
  {
    group: "System",
    items: [
      { to: "/audit", label: "Audit", icon: ListIcon, tone: "neutral" },
      { to: "/settings", label: "Settings", icon: SlidersIcon, tone: "neutral" },
    ],
  },
];

/**
 * The phone's tab bar holds the pages used from a pocket; the rest sit behind
 * "More". Order is the bar's order.
 */
export const TAB_PATHS = ["/sessions", "/tasks", "/chat", "/review"];

const ALL = NAV.flatMap(({ group, items }) => items.map((item) => ({ group, ...item })));

/** The group and page a path belongs to ("/tasks/t1" is Tasks), or undefined. */
export function placeOf(pathname: string) {
  return ALL.find(({ to }) => pathname === to || pathname.startsWith(`${to}/`));
}

/** The pages in the tab bar (sidebar order, which is also the bar's order). */
export const TAB_ITEMS: NavEntry[] = ALL.filter(({ to }) => TAB_PATHS.includes(to));

/** The pages that are not in the tab bar, in sidebar order. */
export const MORE_ITEMS: NavEntry[] = ALL.filter(({ to }) => !TAB_PATHS.includes(to));
