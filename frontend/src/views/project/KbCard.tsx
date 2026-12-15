import { useEffect, useRef, useState } from "react";
import { AdrRequestsCard } from "../../components/knowledge/AdrRequestsCard";
import { BeaconPagesCard } from "../../components/knowledge/BeaconPagesCard";
import { KbConnectionCard } from "../../components/knowledge/KbConnectionCard";
import { KbDocsCard } from "../../components/knowledge/KbDocsCard";
import { KbOffNotice, NoKbPath } from "../../components/knowledge/KbNotices";
import { needsAttention } from "../../components/knowledge/kbWrites";
import { PageError } from "../../components/shell";
import { Callout, Skeleton } from "../../components/ui";
import { useProjectKb } from "../../kb";
import { useProject } from "../../queries";
import { useIsMobile } from "../../useIsMobile";

/** After linking the folder the connection card has the focus; after unlinking, the callout that offers to link. */
type Focus = "connection" | "no-path" | null;

/**
 * The project's KB tab: what Beacon knows of the project's folder in the knowledge base, the pages
 * it writes there (and the way out when it stopped), the ADRs it turns decisions into, and the
 * pages agents read. Two columns on a desktop; on a phone one column with the connection last and
 * a line on top when a page needs you.
 */
export function KbCard({ slug }: { slug: string }) {
  const phone = useIsMobile();
  const query = useProjectKb(slug);
  const name = useProject(slug).data?.name ?? slug;
  const [focus, setFocus] = useState<Focus>(null);
  const connection = useRef<HTMLElement>(null);
  const noPath = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focus === "connection") connection.current?.focus();
    if (focus === "no-path") noPath.current?.focus();
    if (focus) setFocus(null);
  }, [focus]);

  if (query.error && !query.data) {
    return (
      <PageError title="Could not load the KB link" error={query.error} onRetry={() => void query.refetch()}>
        The ledger and the rest of the project still work.
      </PageError>
    );
  }
  const kb = query.data;
  if (!kb) {
    return (
      <div className="pk-stack">
        <Skeleton kind="card" count={3} label="Loading the KB link" announce />
      </div>
    );
  }
  if (!kb.enabled) return <KbOffNotice />;
  if (!kb.kb_path) {
    return (
      <div ref={noPath} tabIndex={-1} className="pk-focus">
        <NoKbPath slug={slug} name={name} onLinked={() => setFocus("connection")} />
      </div>
    );
  }

  const stuck = needsAttention(kb.owned);
  const conflicts = stuck.filter((page) => page.state === "conflict").length;
  const failed = stuck.length - conflicts;
  const pages = <BeaconPagesCard kb={kb} />;
  const requests = <AdrRequestsCard requests={kb.adr_requests} browseUrl={kb.browse_url} />;
  const connectionCard = (
    <KbConnectionCard slug={slug} kb={kb} ref={connection} onUnlinked={() => setFocus("no-path")} />
  );
  const decisions = <KbDocsCard kind="adr" pages={kb.adrs} browseUrl={kb.browse_url} />;
  const canonical = <KbDocsCard kind="canonical" pages={kb.canonical} browseUrl={kb.browse_url} />;

  return (
    <div className="pk-kb">
      {query.error && (
        <PageError title="Could not refresh the KB link" error={query.error} onRetry={() => void query.refetch()} tone="waiting">
          The cards below are from the last time it loaded.
        </PageError>
      )}
      {phone ? (
        <div className="pk-stack">
          {stuck.length > 0 && (
            <Callout tone="waiting" title="Needs you">
              {[
                conflicts > 0 && `${conflicts} ${conflicts === 1 ? "page" : "pages"} in conflict`,
                failed > 0 && `${failed} failed ${failed === 1 ? "write" : "writes"}`,
              ]
                .filter(Boolean)
                .join(", ")}
            </Callout>
          )}
          {pages}
          {requests}
          {decisions}
          {canonical}
          {connectionCard}
        </div>
      ) : (
        <div className="pk-columns">
          <div className="pk-stack">
            {pages}
            {requests}
          </div>
          <div className="pk-stack">
            {connectionCard}
            {decisions}
            {canonical}
          </div>
        </div>
      )}
    </div>
  );
}
