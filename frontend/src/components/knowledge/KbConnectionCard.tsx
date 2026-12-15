import type { Ref } from "react";
import type { ProjectKb } from "../../api/kb";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { SafeCopyButton } from "../sessions/SafeCopy";
import { BookIcon, ExternalIcon } from "../settings/icons";
import { FactList, FactStack, LinkButton } from "../ui";
import { Section } from "./Section";
import { safeKbHref } from "./kbWrites";
import { UnlinkKbFolder } from "./UnlinkKbFolder";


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
        <FactStack layout={layout} label="Last poll" mono value={polled} />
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
      {kb.kb_path && (
        <div className="pk-foot">
          <UnlinkKbFolder slug={slug} path={kb.kb_path} onUnlinked={onUnlinked} />
        </div>
      )}
    </Section>
  );
}
