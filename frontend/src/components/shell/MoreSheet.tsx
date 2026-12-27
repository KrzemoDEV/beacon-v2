import { useId, type ComponentType } from "react";
import { Link } from "react-router";
import { MORE_ITEMS } from "../../navigation";
import { useHealth, useMachines, useProjects } from "../../queries";
import { DEFAULT_STALE_AFTER_S } from "../../systemStatus";
import { ChevronRightIcon, LogOutIcon } from "../icons";
import { BottomSheet, Button, type Tone } from "../ui";
import { machinesCaption, projectsCaption } from "./moreCaptions";
import { SystemStatus } from "./SystemStatus";
import type { Connection } from "./usePanelStream";

/** The caption of the pages that say the same thing every time. */
const STATIC_CAPTIONS: Record<string, string> = {
  "/pulls": "Read, approve and merge, with or without a task",
  "/audit": "Who did what in the panel, and when",
  "/settings": "AI endpoint, action policies, panel login",
};

/**
 * A page link in the More sheet: a 56 px row with the section's icon (grey at rest, in its hue
 * and with the accent bar while it is the current page) and one line saying what is there. The
 * caption is the link's description (`aria-describedby`), not part of its name.
 */
function SheetNavRow({
  to,
  label,
  caption,
  icon: Icon,
  tone,
  current,
  onNavigate,
}: {
  to: string;
  label: string;
  caption: string;
  icon: ComponentType;
  tone: Tone;
  current: boolean;
  onNavigate: () => void;
}) {
  const captionId = useId();
  return (
    <Link
      to={to}
      className="app-sheet-row ui-hue"
      data-tone={tone}
      aria-current={current ? "page" : undefined}
      aria-describedby={captionId}
      onClick={onNavigate}
    >
      <span className="app-sheet-icon">
        <Icon />
      </span>
      <span className="app-sheet-text">
        <span className="app-sheet-label">{label}</span>
        {/* Hidden from the name, which is the page, and read as the link's description instead. */}
        <span id={captionId} className="app-sheet-caption" aria-hidden="true">
          {caption}
        </span>
      </span>
      <span className="app-sheet-chevron">
        <ChevronRightIcon />
      </span>
    </Link>
  );
}

/** What is inside the sheet. Separate so its queries are read only while the sheet is open. */
function MoreSheetBody({
  current,
  connection,
  onClose,
  onLogOut,
}: {
  current: string | null;
  connection: Connection;
  onClose: () => void;
  onLogOut: () => void;
}) {
  const machines = useMachines().data;
  const projects = useProjects().data;
  const staleAfter = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;

  const captions: Record<string, string> = {
    ...STATIC_CAPTIONS,
    "/machines": machinesCaption(machines, staleAfter, Date.now()),
    "/projects": projectsCaption(projects),
  };

  return (
    <div className="app-sheet-content">
      <ul className="app-sheet-list">
        {MORE_ITEMS.map(({ to, label, icon, tone }) => (
          <li key={to}>
            <SheetNavRow
              to={to}
              label={label}
              caption={captions[to]}
              icon={icon}
              tone={tone}
              current={to === current}
              onNavigate={onClose}
            />
          </li>
        ))}
      </ul>
      <SystemStatus connection={connection} detailed />
      <Button variant="secondary" size="lg" icon={<LogOutIcon />} className="app-sheet-logout" onClick={onLogOut}>
        Log out
      </Button>
    </div>
  );
}

/**
 * What the tab bar has no room for: the other pages (with a live caption each), the system status
 * and Log out, in a bottom sheet. It closes by Close, the scrim, Esc, or by going to a page.
 */
export function MoreSheet({
  open,
  onClose,
  current,
  connection,
  onLogOut,
}: {
  open: boolean;
  onClose: () => void;
  /** The path of the page that is open. */
  current: string | null;
  connection: Connection;
  onLogOut: () => void;
}) {
  return (
    <BottomSheet open={open} onClose={onClose} title="More">
      <MoreSheetBody current={current} connection={connection} onClose={onClose} onLogOut={onLogOut} />
    </BottomSheet>
  );
}
