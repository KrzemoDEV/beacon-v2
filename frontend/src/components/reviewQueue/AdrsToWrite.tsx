import { useState } from "react";
import { useAdrsToWrite } from "../../kb";
import { useIsMobile } from "../../useIsMobile";
import { FileIcon } from "../icons";
import { adrPill } from "../knowledge/AdrRequestsCard";
import { PageError } from "../shell/PageError";
import { Button, Card, SectionCount, SectionHeader, StatusPill } from "../ui";
import { AdrDraftEditor } from "./AdrDraftEditor";

/**
 * "ADRs to write": accepted decisions waiting for a draft, being drafted, or drafted and waiting
 * for the operator to publish, across the projects (or in `project`). Each opens its draft editor.
 * Nothing shows when there is nothing to write.
 *
 * A row leads with the decision itself (its summary, two lines until the row is opened), then
 * the subject key, the ledger number and the project in one quiet line, and the state with the
 * Draft button at the end (under the words on a phone). The editor opens inside the row.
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
        <ul className="rq-adrw-list">
          {items.map(({ request, project_slug, project_name, summary }) => {
            const pill = adrPill(request.state);
            const shown = open === request.id;
            return (
              <li
                key={request.id}
                className="rq-adrw"
                data-layout={phone ? "stack" : "row"}
                data-open={shown || undefined}
                aria-label={`ADR request for ${request.subject}, ${pill.label}`}
              >
                <div className="rq-adrw-text">
                  <p className="rq-adrw-summary">{summary}</p>
                  <p className="rq-adrw-meta">
                    <code className="rq-adrw-subject">{request.subject}</code>
                    <span className="rq-adrw-seq">#{request.ledger_seq}</span>
                    <span className="rq-adrw-project">{project_name || project_slug}</span>
                  </p>
                  {request.error && (
                    <span role="alert" className="pk-error">
                      {request.error}
                    </span>
                  )}
                </div>
                <div className="rq-adrw-end">
                  <StatusPill size="sm" tone={pill.tone} label={pill.label} />
                  <Button
                    variant={shown ? "ghost" : "secondary"}
                    size={phone ? "lg" : "sm"}
                    aria-expanded={shown}
                    aria-label={`${shown ? "Close" : "Open"} the draft for ${request.subject}`}
                    onClick={() => setOpen(shown ? null : request.id)}
                  >
                    {shown ? "Close" : "Draft"}
                  </Button>
                </div>
                {shown && (
                  <div className="rq-adrw-editor">
                    <AdrDraftEditor request={request} />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </Card>
  );
}
