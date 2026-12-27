import { useId, useMemo, useState } from "react";
import type { Project } from "../../api/client";
import { parseMarkdown } from "../../eventText";
import { useHealth } from "../../queries";
import { DEFAULT_STALE_AFTER_S } from "../../systemStatus";
import { useIsMobile } from "../../useIsMobile";
import { SlidersIcon } from "../icons";
import { CopyButton } from "../CopyButton";
import { Markdown } from "../Markdown";
import { Button, FactList, FactRow } from "../ui";
import { OverviewSection } from "./OverviewSection";
import { guidelineCount, longAgo, staleLabel } from "./projectView";

/** The project's review guidelines, rendered; on a phone cut to two lines until "Show all N guidelines". */
function Guidelines({ text }: { text: string | null }) {
  const phone = useIsMobile();
  const id = useId();
  const [open, setOpen] = useState(false);
  const blocks = useMemo(() => (text ? parseMarkdown(text, { headings: true }) : []), [text]);
  const count = guidelineCount(blocks);
  // Collapsed on a phone: the first item (or paragraph) only.
  const more = count > 1 || blocks.length > 1 || (text?.length ?? 0) > 120;

  if (!text) {
    return (
      <div className="proj-guidelines">
        <h3 className="proj-kicker">Review guidelines</h3>
        <p className="proj-muted">None: reviewers get Beacon's own instructions only.</p>
      </div>
    );
  }
  return (
    <div className="proj-guidelines">
      <h3 className="proj-kicker">
        Review guidelines{phone && count > 1 ? ` · ${count}` : ""}
      </h3>
      <div id={id} className="proj-guidelines-text" data-cut={(phone && !open) || undefined}>
        <Markdown blocks={blocks} />
      </div>
      {phone && more && (
        <Button variant="ghost" size="lg" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
          {open ? "Show fewer" : count > 1 ? `Show all ${count} guidelines` : "Show all"}
        </Button>
      )}
    </div>
  );
}

/**
 * The project's details as a read view: name, slug, KB path, the staleness threshold, when it was
 * created, and the review guidelines rendered. Editing is the form behind "Edit" in the header.
 */
export function DetailsCard({ project }: { project: Project }) {
  const phone = useIsMobile();
  const serverDefault = useHealth().data?.stale_after_seconds ?? DEFAULT_STALE_AFTER_S;
  return (
    <OverviewSection tone="projects" icon={<SlidersIcon />} title="Details" caption="Used by reviews, the KB and staleness">
      <FactList>
        <FactRow label="Name" value={project.name} />
        {!phone && (
          <FactRow
            label="Slug"
            mono
            value={project.slug}
            action={<CopyButton iconOnly value={project.slug} what="slug" />}
          />
        )}
        <FactRow label="KB path" mono={project.kb_path !== null} value={project.kb_path ?? "not linked"} />
        <FactRow label="Stale after" value={staleLabel(project.stale_after_seconds, serverDefault)} />
        <FactRow label="Created" value={longAgo(project.created_at)} />
      </FactList>
      <Guidelines text={project.review_guidelines} />
    </OverviewSection>
  );
}
