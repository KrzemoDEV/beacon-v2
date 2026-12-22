import { Fragment, useState } from "react";
import { useAdrsToWrite } from "../../kb";
import { useIsMobile } from "../../useIsMobile";
import { FileIcon } from "../icons";
import { adrPill } from "../knowledge/AdrRequestsCard";
import { DocRow } from "../knowledge/DocRow";
import { PageError } from "../shell/PageError";
import { Button, Card, SectionCount, SectionHeader, StatusPill } from "../ui";
import { AdrDraftEditor } from "./AdrDraftEditor";

/**
 * "ADRs to write": accepted decisions waiting for a draft, being drafted, or drafted and waiting
 * for the operator to publish, across the projects (or in `project`). Each opens its draft editor.
 * Nothing shows when there is nothing to write.
 */
export function AdrsToWrite({ project }: { project: string | null }) {
  const phone = useIsMobile();
  const list = useAdrsToWrite();
  const [open, setOpen] = useState<number | null>(null);
  const items = (list.data ?? []).filter((item) => project === null || item.project_slug === project);
  if (list.error && !list.data)
    return <PageError title="Could not load the ADRs to write" error={list.error} onRetry={() => void list.refetch()} />;
  if (items.length === 0) return null;
  return (
    <Card as="section" flush aria-labelledby="rq-adrs-title" className="rq-section">
      <SectionHeader
        tone="accent"
        id="rq-adrs-title"
        title="ADRs to write"
        caption="Accepted decisions: generate a draft, review it, publish it."
        icon={<FileIcon />}
        end={<SectionCount>{items.length}</SectionCount>}
      />
      <div className="rq-section-body">
        <ul className="pk-list">
          {items.map(({ request, project_slug, project_name, summary }) => {
            const pill = adrPill(request.state);
            const shown = open === request.id;
            return (
              <Fragment key={request.id}>
                <DocRow
                  label={`ADR request for ${request.subject}, ${pill.label}`}
                  icon={<FileIcon />}
                  stack={phone}
                  title={
                    <>
                      {request.subject} · #{request.ledger_seq}
                    </>
                  }
                  detail={`${project_name || project_slug} · ${summary}`}
                  error={request.error}
                  status={<StatusPill size="sm" tone={pill.tone} label={pill.label} />}
                  end={
                    <Button
                      variant="ghost"
                      size={phone ? "lg" : "sm"}
                      aria-expanded={shown}
                      aria-label={`${shown ? "Close" : "Open"} the draft for ${request.subject}`}
                      onClick={() => setOpen(shown ? null : request.id)}
                    >
                      {shown ? "Close" : "Draft"}
                    </Button>
                  }
                />
                {shown && (
                  <li>
                    <AdrDraftEditor request={request} />
                  </li>
                )}
              </Fragment>
            );
          })}
        </ul>
      </div>
    </Card>
  );
}
