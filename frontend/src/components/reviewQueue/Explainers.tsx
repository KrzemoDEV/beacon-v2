import type { ReactNode } from "react";
import { CheckSquareIcon, ChevronDownIcon, FileIcon, ListIcon, LockIcon, XIcon } from "../icons";
import { HelpIcon } from "./icons";
import { Card, SectionHeader } from "../ui";

function Step({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <li className="rq-step">
      <span className="rq-step-icon" aria-hidden="true">
        {icon}
      </span>
      <span>{children}</span>
    </li>
  );
}

/** What a verdict does, as the list both the side card and the phone's fold-out show. */
export function AcceptSteps() {
  return (
    <ul className="rq-steps">
      <Step icon={<ListIcon />}>
        <b>A verdict entry is appended</b> to the ledger; the proposal itself is never edited.
      </Step>
      <Step icon={<FileIcon />}>
        <b>The next free ADR page</b> is written in the project&apos;s KB space (when the project has a KB path).
      </Step>
      <Step icon={<LockIcon />}>
        <b>A page you edited is never overwritten:</b> Beacon stops and asks.
      </Step>
      <Step icon={<XIcon />}>
        <b>Rejecting</b> appends a rejection with your reason; the subject keeps what is in force.
      </Step>
    </ul>
  );
}

/** The desktop's side column: what accepting does, and who may propose. */
export function ReviewAside() {
  return (
    <aside className="rq-aside" aria-label="How review works">
      <Card flush as="section" aria-labelledby="rq-accept-title">
        <SectionHeader
          tone="neutral"
          id="rq-accept-title"
          title="When you accept"
          caption="What Beacon does with your verdict"
          icon={<CheckSquareIcon />}
        />
        <div className="rq-aside-body">
          <AcceptSteps />
        </div>
      </Card>
      <Card flush as="section" aria-labelledby="rq-who-title">
        <SectionHeader tone="neutral" id="rq-who-title" title="Who proposes" caption="Agents propose, only you decide" icon={<HelpIcon />} />
        <p className="rq-aside-body rq-who">
          Agents propose with <code>ledger_append</code> or <code>beacon-log</code>. To record a decision yourself,
          add it in the project&apos;s Ledger: yours count as accepted at once.
        </p>
      </Card>
    </aside>
  );
}

/** The phone's version: one folded line under the list. */
export function AcceptFold() {
  return (
    <details className="rq-fold">
      <summary className="rq-fold-summary">
        <span className="rq-fold-text">
          <b>When you accept</b>
          <span>Verdict entry, ADR page, nothing overwritten</span>
        </span>
        <span className="rq-fold-chevron" aria-hidden="true">
          <ChevronDownIcon />
        </span>
      </summary>
      <AcceptSteps />
    </details>
  );
}
