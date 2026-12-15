import { useEffect, useId, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { KbWrite, ProjectKb, ResolveAction } from "../../api/kb";
import { useIsMobile } from "../../useIsMobile";
import { PencilIcon, RefreshIcon } from "../icons";
import { Button, Callout, EmptyState } from "../ui";
import { Section } from "./Section";
import { KbWriteRow } from "./KbWriteRow";
import { ResolveConflict } from "./ResolveConflict";
import { writeProblems } from "./kbWrites";
import { kbRefusal, useResolveWrite } from "./useKbActions";

/**
 * Beacon's own pages in the KB: the digest and the daily notes, each with its state and the way out
 * when Beacon stopped writing it. Beacon never overwrites what someone else edited, so a conflict
 * waits here for a human: Resolve… for a conflict, Resume / Detach for an error, Resume for a
 * detached page. When KB writes are off the card is read-only: Overwrite and Resume say why they
 * are unavailable, Detach still works (it only changes what Beacon does).
 */
export function BeaconPagesCard({ kb }: { kb: ProjectKb }) {
  const phone = useIsMobile();
  const noteId = useId();
  const problems = writeProblems(kb.owned);
  return (
    <Section
      tone="projects"
      icon={<PencilIcon />}
      title="Beacon’s pages"
      caption={
        phone
          ? [`${kb.owned_total} ${kb.owned_total === 1 ? "page" : "pages"}`, problems].filter(Boolean).join(" · ")
          : ["Pages Beacon writes into the KB", problems].filter(Boolean).join(" · ")
      }
    >
      {!kb.writes_enabled && (
        <Callout
          tone="idle"
          title="Read-only"
          extra={
            <>
              Set <code>BEACON_KB_WRITE_URL</code> and restart to turn writes on. Detach still works.
            </>
          }
        >
          <span id={noteId}>KB writes are off, so Beacon cannot write its pages here.</span>
        </Callout>
      )}
      {kb.owned.length === 0 ? (
        <EmptyState tone="projects" size="sm" title="Nothing written yet">
          Beacon has not written a page for this project in the KB.
        </EmptyState>
      ) : (
        <ul className="pk-list">
          {kb.owned.map((page) => (
            <PageRow key={page.id} page={page} writable={kb.writes_enabled} noteId={noteId} stack={phone} />
          ))}
        </ul>
      )}
      {kb.owned_total > kb.owned.length && (
        <p className="pk-more">
          Showing {kb.owned.length} of {kb.owned_total} pages: the newest daily notes and every page that needs you.
        </p>
      )}
    </Section>
  );
}

/**
 * One page and its actions. It owns its request, so what a refusal says stays on this page when
 * another page is acted on, and while one action runs the page's other button waits.
 */
function PageRow({ page, writable, noteId, stack }: { page: KbWrite; writable: boolean; noteId: string; stack: boolean }) {
  const resolve = useResolveWrite();
  const row = useRef<HTMLLIElement>(null);
  // The page's buttons may be gone once its state changes: the focus goes to its row.
  const [focusRow, setFocusRow] = useState(false);
  useEffect(() => {
    if (!focusRow) return;
    row.current?.focus();
    setFocusRow(false);
  }, [focusRow]);

  const size = stack ? "lg" : "sm";
  const busy = resolve.isPending;
  const running = (action: ResolveAction) => busy && resolve.variables?.action === action;
  const run = (action: ResolveAction) => resolve.mutate({ id: page.id, action }, { onSuccess: () => setFocusRow(true) });
  const refusal = resolve.error ? kbRefusal(resolve.error) : null;

  const resume = (
    <Button
      size={size}
      icon={<RefreshIcon />}
      loading={running("resume")}
      aria-disabled={!writable || busy || undefined}
      aria-describedby={writable ? undefined : noteId}
      aria-label={`Resume ${page.path}`}
      onClick={() => run("resume")}
    >
      Resume
    </Button>
  );
  let actions: ReactNode = null;
  if (page.state === "conflict") {
    actions = <ResolveConflict write={page} writable={writable} pending={busy} error={refusal} onResolve={run} />;
  } else if (page.state === "error") {
    actions = (
      <>
        {resume}
        <Button
          size={size}
          loading={running("detach")}
          aria-disabled={busy || undefined}
          aria-label={`Detach ${page.path}`}
          onClick={() => run("detach")}
        >
          Detach
        </Button>
      </>
    );
  } else if (page.state === "detached") {
    actions = resume;
  }
  return (
    <KbWriteRow
      ref={row}
      write={page}
      stack={stack}
      actions={actions}
      // A conflict shows a refusal inside its popover; the other rows have no popover.
      error={page.state === "conflict" ? null : refusal}
    />
  );
}
