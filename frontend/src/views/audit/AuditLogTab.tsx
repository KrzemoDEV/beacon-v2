import { useId, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router";
import type { AuditRow } from "../../api/audit";
import { useAudit, useAuditCounts } from "../../audit";
import { AUDIT_COLUMNS, AuditLogRow } from "../../components/audit/AuditLogRow";
import { formatShortDate, groupByDay, type DayGroup } from "../../components/audit/auditFormat";
import { ListIcon } from "../../components/icons";
import { PageError } from "../../components/shell";
import { Button, Card, EmptyState, SectionHeader, Skeleton } from "../../components/ui";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { ActorFilter, ActorFilterSheet, OutcomeTabs } from "./AuditFilters";
import { readSelection, toFilter, writeSelection, type AuditSelection } from "./auditFilter";

const number = new Intl.NumberFormat("en-GB");

/** The day headings on a phone are short: the weekday is in each card's tooltip. */
const SHORT_DAY = { today: "Today", yesterday: "Yesterday", earlier: "Earlier" } as const;

/** Audit -> Audit log: what happened in Beacon, newest first, filtered on the server. */
export function AuditLogTab() {
  const phone = useIsMobile();
  const now = useNow(30_000);
  const [params, setParams] = useSearchParams();
  // The filter is in the address: a link keeps it, and Back leaves it.
  const selection = readSelection(params);
  const filter = toFilter(selection);
  const log = useAudit(filter);
  const counts = useAuditCounts(filter);
  // One entry is open at a time (its full values and Copy buttons under the row).
  const [openId, setOpenId] = useState<number | null>(null);

  const rows = log.data?.pages.flat() ?? [];
  const filtered = selection.tab !== "all" || selection.groups.length > 0;
  const total = counts.data?.total;
  const choose = (next: AuditSelection) => setParams(writeSelection(params, next), { replace: true });
  const filters = { selection, counts: counts.data, onChange: choose };
  const toggle = (id: number) => setOpenId(openId === id ? null : id);

  const body = log.isPending ? (
    <div className="audit-body-pad">
      <Skeleton
        kind={phone ? "card" : "row"}
        count={phone ? 5 : 8}
        label="Loading the audit log"
        announce
      />
    </div>
  ) : !log.data ? (
    // Not `isError`: a failed "Load older" is also an error, and the rows are still good.
    <div className="audit-body-pad">
      <PageError title="Could not load the audit log" error={log.error} onRetry={() => void log.refetch()} />
    </div>
  ) : rows.length === 0 ? (
    <div className="audit-body-pad">
      {filtered ? (
        <EmptyState
          size="sm"
          live
          title="No entries match these filters"
          actions={
            <Button size={phone ? "lg" : "sm"} onClick={() => choose({ tab: "all", groups: [] })}>
              Clear filters
            </Button>
          }
        >
          Pick another outcome or actor, or clear the filters to see everything.
        </EmptyState>
      ) : (
        <EmptyState icon={<ListIcon />} title="Nothing has been recorded yet">
          Beacon writes a line here for every change: a login, a task, a policy. The first one will show
          up on its own.
        </EmptyState>
      )}
    </div>
  ) : phone ? (
    <Cards rows={rows} now={now} openId={openId} onToggle={toggle} />
  ) : (
    <Table rows={rows} now={now} openId={openId} onToggle={toggle} />
  );

  const more = log.hasNextPage && (
    <div className={phone ? "audit-more" : undefined}>
      <Button
        variant="secondary"
        size={phone ? "lg" : "sm"}
        loading={log.isFetchingNextPage}
        onClick={() => void log.fetchNextPage()}
      >
        Load older
      </Button>
      {log.isFetchNextPageError && (
        <p role="alert" className="audit-more-error">
          Could not load older entries: {log.error?.message}
        </p>
      )}
    </div>
  );

  if (phone) {
    return (
      <>
        <OutcomeTabs {...filters} fill />
        <div className="audit-meta-row">
          <span role="status">
            {rows.length > 0 && (
              <>
                <b>{number.format(rows.length)}</b>
                {total !== undefined && (
                  <>
                    {" "}
                    of <b>{number.format(total)}</b>
                  </>
                )}{" "}
                · newest first
              </>
            )}
          </span>
          <ActorFilterSheet {...filters} />
        </div>
        {body}
        {more}
      </>
    );
  }

  return (
    <Card as="section" flush aria-labelledby="audit-log-title">
      <SectionHeader
        id="audit-log-title"
        tone="neutral"
        icon={<ListIcon />}
        title="Audit log"
        caption="Everything Beacon recorded, newest first · read only"
      />
      <div className="audit-toolbar">
        <OutcomeTabs {...filters} fill={false} />
        <ActorFilter {...filters} />
      </div>
      {body}
      {rows.length > 0 && (
        <div className="audit-foot">
          <span className="audit-foot-text" role="status">
            Showing <b>{number.format(rows.length)}</b>
            {total !== undefined && (
              <>
                {" "}
                of <b>{number.format(total)}</b>
              </>
            )}
            {log.hasNextPage && <> · back to {formatShortDate(rows[rows.length - 1].at, new Date(now))}</>}
          </span>
          {more}
        </div>
      )}
    </Card>
  );
}

type ListProps = {
  rows: readonly AuditRow[];
  now: number;
  openId: number | null;
  onToggle: (id: number) => void;
};

/** The desktop log: a table of rows under day headings. */
function Table({ rows, now, openId, onToggle }: ListProps) {
  return (
    <div className="audit-table" role="table" aria-label="Audit log">
      <div role="row" className="audit-head-row">
        {AUDIT_COLUMNS.map((name) => (
          <div key={name} role="columnheader" className="audit-head-cell">
            {name}
          </div>
        ))}
      </div>
      <div role="rowgroup" className="audit-rows">
        {groupByDay(rows, new Date(now)).map((group) => (
          <DayRows key={group.key} label={group.label} count={group.rows.length}>
            {group.rows.map((entry) => (
              <AuditLogRow
                key={entry.id}
                entry={entry}
                layout="row"
                now={now}
                expanded={openId === entry.id}
                onToggle={() => onToggle(entry.id)}
              />
            ))}
          </DayRows>
        ))}
      </div>
    </div>
  );
}

function DayRows({ label, count, children }: { label: string; count: number; children: ReactNode }) {
  return (
    <>
      <div role="row" className="audit-day">
        <span role="rowheader" aria-colspan={AUDIT_COLUMNS.length}>
          {label}
        </span>
        <span role="cell" className="audit-day-count">{count}</span>
      </div>
      {children}
    </>
  );
}

/** The phone's log: cards under day headings. */
function Cards({ rows, now, openId, onToggle }: ListProps) {
  return (
    <div className="audit-cards">
      {groupByDay(rows, new Date(now)).map((group) => (
        <DayCards key={group.key} group={group} now={now} openId={openId} onToggle={onToggle} />
      ))}
    </div>
  );
}

function DayCards({ group, now, openId, onToggle }: Omit<ListProps, "rows"> & { group: DayGroup }) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className="audit-cards">
      <h2 id={headingId} className="audit-day" data-layout="card" title={group.label}>
        {SHORT_DAY[group.key]}
        <span className="audit-day-count">{group.rows.length}</span>
      </h2>
      <div role="list" aria-label={`${SHORT_DAY[group.key]} entries`} className="audit-cards">
        {group.rows.map((entry) => (
          <AuditLogRow
            key={entry.id}
            entry={entry}
            layout="card"
            now={now}
            expanded={openId === entry.id}
            onToggle={() => onToggle(entry.id)}
          />
        ))}
      </div>
    </section>
  );
}
