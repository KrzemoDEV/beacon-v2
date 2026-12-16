import type { Ref } from "react";
import type { ProjectKb } from "../../api/kb";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { RefreshIcon } from "../icons";
import { SafeCopyButton } from "../SafeCopy";
import { BookIcon, ExternalIcon } from "../settings/icons";
import { Button, FactList, FactStack, LinkButton } from "../ui";
import { Section } from "./Section";
import { safeKbHref } from "./kbWrites";
import { UnlinkKbFolder } from "./UnlinkKbFolder";
import { type RereadState, useKbRefreshNow } from "./useKbRefreshNow";

/** What the card says of a re-read, in words (the button only shows that something is running). */
function rereadNote(state: RereadState): string {
  switch (state.kind) {
    case "pending":
      return "Reading the KB…";
    case "done":
      return "Done: the KB was read again.";
    case "slow":
      return "Still waiting: the read is queued, and Last poll shows when it has run.";
    default:
      return "";
  }
}

/**
 * What Beacon knows of the project's KB link: the folder (with Copy), when the KB was last read,
 * whether Beacon may write, and a way into the KB's own viewer. Unlinking is the one consequential
 * action here and sits at the foot, behind a confirmation. The card takes the focus (`ref`) when
 * the folder has just been linked.
 */
export function KbConnectionCard({
  slug,
  kb,
  ref,
  onUnlinked,
}: {
  slug: string;
  kb: ProjectKb;
  ref?: Ref<HTMLElement>;
  onUnlinked: () => void;
}) {
  const phone = useIsMobile();
  const layout = phone ? "stack" : "row";
  const root = safeKbHref(kb.browse_url, kb.kb_path ?? "");
  const polled = kb.last_poll_at ? `${ago(kb.last_poll_at)} ago` : "not read yet";
  const reread = useKbRefreshNow(slug);
  const note = rereadNote(reread.state);
  return (
    <Section
      ref={ref}
      tone="machines"
      icon={<BookIcon />}
      title="Knowledge base"
      caption={phone && kb.last_poll_at ? `Connected · polled ${polled}` : "Connected"}
    >
      <FactList>
        <FactStack
          layout={layout}
          label="KB path"
          mono
          value={kb.kb_path ?? ""}
          action={kb.kb_path ? <SafeCopyButton value={kb.kb_path} what="KB path" /> : undefined}
        />
        <FactStack
          layout={layout}
          label="Last poll"
          mono
          value={polled}
          action={
            <Button
              variant="secondary"
              size={phone ? "lg" : "sm"}
              icon={<RefreshIcon />}
              loading={reread.state.kind === "pending"}
              onClick={reread.start}
            >
              Re-read now
            </Button>
          }
        />
        <FactStack
          layout={layout}
          label="Beacon writes"
          value={kb.writes_enabled ? "on" : "off"}
          state={kb.writes_enabled ? "on" : "off"}
        />
        <FactStack
          layout={layout}
          label="Browse"
          value={root ? "in the KB viewer" : "no viewer address is set"}
          action={
            root ? (
              <LinkButton href={root} variant="ghost" size={phone ? "lg" : "sm"} icon={<ExternalIcon />} aria-label="Open the KB viewer">
                Open
              </LinkButton>
            ) : undefined
          }
        />
      </FactList>
      {/* A live region that is always there: a status inserted with its text is not announced. It is
          emptied, not `hidden` (which takes it out of the accessibility tree); `:empty` collapses it. */}
      <p className="pk-note" role="status">
        {note}
      </p>
      {reread.state.kind === "failed" && (
        <div role="alert" className="pk-error">
          <p>The read failed: {reread.state.message}</p>
          <Button variant="secondary" size={phone ? "lg" : "sm"} icon={<RefreshIcon />} onClick={reread.start}>
            Retry
          </Button>
        </div>
      )}
      {reread.state.kind === "refused" && (
        <p role="alert" className="pk-error">
          {reread.state.message}
        </p>
      )}
      {kb.kb_path && (
        <div className="pk-foot">
          <UnlinkKbFolder slug={slug} path={kb.kb_path} onUnlinked={onUnlinked} />
        </div>
      )}
    </Section>
  );
}
