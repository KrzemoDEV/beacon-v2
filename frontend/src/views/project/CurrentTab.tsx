import { ListIcon } from "../../components/icons";
import { HelpIcon } from "../../components/project/icons";
import { PageError } from "../../components/shell/PageError";
import { Card, EmptyState, SectionHeader, SegmentedTabs, Skeleton, type SegmentedItem } from "../../components/ui";
import { CurrentSubject } from "../../components/project/CurrentSubject";
import { useUrlChoice } from "../../components/sessions/useUrlChoice";
import { useLedgerCurrent, useLedgerTargets } from "../../ledger";
import { useIsMobile } from "../../useIsMobile";

type Show = "all" | "waiting" | "settled";
const SHOWS: readonly Show[] = ["all", "waiting", "settled"];

const CAPTION = "Per subject: what is in force and what waits to replace it";

/**
 * The compacted view of the ledger: per subject, the decision a human accepted and the proposal
 * waiting to replace it, with Accept / Reject on the proposal. Agents' digests open with the same
 * list. Only subjects that are decided or being decided are listed; findings, questions and
 * handoffs stay in the Ledger tab.
 */
export function CurrentTab({ slug, archived }: { slug: string; archived: boolean }) {
  const phone = useIsMobile();
  const [show, setShow] = useUrlChoice<Show>("show", SHOWS, "all");
  const query = useLedgerCurrent(slug);
  const items = (query.data ?? []).filter((item) => item.accepted || item.pending);
  const waiting = items.filter((item) => item.pending);
  const settled = items.filter((item) => !item.pending);
  const shown = show === "waiting" ? waiting : show === "settled" ? settled : items;

  // The proposals the entries in force were made from, for "from #103".
  const originIds = items.flatMap((item) => item.accepted?.derived_from.slice(0, 1) ?? []).sort();
  const origins = useLedgerTargets(slug, originIds);
  const originOf = (id: string | undefined) => origins.data?.find((entry) => entry.id === id);

  const filters: SegmentedItem[] = [
    { value: "all", label: "All", count: items.length },
    { value: "waiting", label: "Waiting for you", count: waiting.length, tone: "accent" },
    { value: "settled", label: "Settled", count: settled.length, tone: "done" },
  ];

  const list =
    shown.length === 0 ? (
      <EmptyState size="sm" live title={show === "waiting" ? "Nothing is waiting for you" : "Nothing is settled yet"}>
        {show === "waiting" ? "Proposals that would replace what is in force show here." : "Accepted decisions and conventions show here."}
      </EmptyState>
    ) : (
      <ul className="proj-cs-list" aria-label="Subjects">
        {shown.map((item) => (
          <CurrentSubject
            key={item.subject}
            slug={slug}
            item={item}
            origin={originOf(item.accepted?.derived_from[0])}
            writable={!archived}
          />
        ))}
      </ul>
    );

  const content = (
    <>
      {query.error && (
        <PageError
          title="Could not load the current decisions"
          error={query.error}
          onRetry={() => void query.refetch()}
        />
      )}
      {query.isPending && <Skeleton kind="row" count={4} label="Loading the current decisions" />}
      {query.data && items.length === 0 && (
        <EmptyState tone="projects" icon={<ListIcon />} title="Nothing decided yet">
          Decisions and conventions agents propose, and the ones you record in the Ledger tab, show here per subject.
        </EmptyState>
      )}
      {items.length > 0 && (
        <>
          <div className="proj-filter-bar">
            <SegmentedTabs label="Show subjects" items={filters} value={show} onChange={(v) => setShow(v as Show)} fill={phone} />
            {!phone && <span className="proj-muted">Agents’ digests open with this list</span>}
          </div>
          {list}
          <p className="proj-note">
            <HelpIcon />
            Only decisions and conventions have subjects; findings, questions and handoffs stay in the Ledger tab.
          </p>
        </>
      )}
    </>
  );

  // A phone has no card around the cards: the caption, the filter and one card per subject.
  if (phone) {
    return (
      <section className="proj-ledger" aria-labelledby="proj-current-title">
        <h2 id="proj-current-title" className="visually-hidden">
          Current decisions and conventions
        </h2>
        <p className="proj-muted">{CAPTION}. Agents’ digests open with this list.</p>
        {content}
      </section>
    );
  }
  return (
    <Card as="section" flush aria-labelledby="proj-current-title">
      <SectionHeader
        id="proj-current-title"
        tone="projects"
        icon={<ListIcon />}
        title="Current decisions and conventions"
        caption={CAPTION}
        end={items.length > 0 ? <span className="proj-count-mono">{items.length} subjects</span> : undefined}
      />
      <div className="proj-section-body">{content}</div>
    </Card>
  );
}
