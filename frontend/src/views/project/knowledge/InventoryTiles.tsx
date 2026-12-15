import type { ReactNode } from "react";
import type { KnowledgeInventory } from "../../../api/kb";
import { BoardIcon, ListIcon } from "../../../components/icons";
import { ChipIcon } from "../../../components/knowledge/icons";
import { KindBars } from "../../../components/knowledge/KindBars";
import { KnowledgeTile } from "../../../components/knowledge/KnowledgeTile";
import { MEMORY_KINDS } from "../../../components/knowledge/memory";
import { BookIcon } from "../../../components/settings/icons";
import { PageError } from "../../../components/shell";
import {
  Callout,
  DonutStat,
  Legend,
  LegendRow,
  Skeleton,
  formatCount,
  taskTone,
  type DonutSlice,
} from "../../../components/ui";
import { useKnowledgeInventory } from "../../../kb";
import { useIsMobile } from "../../../useIsMobile";

// The task statuses the ring shows, in the board's order; a session picking a task up and working on it
// are one slice ("active", as on the board).
const TASK_SLICES: { label: string; statuses: string[]; tone: DonutSlice["tone"] }[] = [
  { label: "queued", statuses: ["queued"], tone: taskTone("queued") },
  { label: "active", statuses: ["assigned", "in_progress"], tone: taskTone("in_progress") },
  { label: "blocked", statuses: ["blocked"], tone: taskTone("blocked") },
  { label: "review", statuses: ["review"], tone: taskTone("review") },
  { label: "done", statuses: ["done"], tone: taskTone("done") },
  { label: "failed", statuses: ["failed"], tone: taskTone("failed") },
  { label: "cancelled", statuses: ["cancelled"], tone: taskTone("cancelled") },
];

/** The ring's slices from the counts per status: only the ones that have tasks. */
export function taskSlices(byStatus: Record<string, number>): DonutSlice[] {
  return TASK_SLICES.map(({ label, statuses, tone }) => ({
    label,
    tone,
    count: statuses.reduce((sum, status) => sum + (byStatus[status] ?? 0), 0),
  })).filter((slice) => slice.count > 0);
}

function Value({ children, unit }: { children: number; unit?: string }) {
  return (
    <p className="pk-tile-value">
      <b>{formatCount(children)}</b>
      {unit && <span>{unit}</span>}
    </p>
  );
}

function TasksTile({ slug, byStatus }: { slug: string; byStatus: Record<string, number> }) {
  const slices = taskSlices(byStatus);
  return (
    <KnowledgeTile label="Tasks" to={`/tasks?project=${encodeURIComponent(slug)}`} tone="tasks" icon={<BoardIcon />}>
      {slices.length === 0 ? (
        <p className="pk-tile-note">No task yet.</p>
      ) : (
        <DonutStat slices={slices} label="tasks" />
      )}
    </KnowledgeTile>
  );
}

function LedgerTile({ project, ledger }: { project: string; ledger: KnowledgeInventory["ledger"] }) {
  const total = Object.values(ledger.by_visibility).reduce((a, b) => a + b, 0);
  // Shared and private first (the two a project has), then whatever else the server counts.
  const keys = [
    ...["shared", "private"].filter((key) => key in ledger.by_visibility),
    ...Object.keys(ledger.by_visibility).filter((key) => key !== "shared" && key !== "private"),
  ];
  return (
    <KnowledgeTile label="Ledger" to={`${project}?tab=ledger`} tone="projects" icon={<ListIcon />}>
      <Value unit={total === 1 ? "entry" : "entries"}>{total}</Value>
      {total === 0 ? (
        <p className="pk-tile-note">No entries yet.</p>
      ) : (
        <Legend>
          {keys.map((key) => (
            <LegendRow key={key} label={key} count={formatCount(ledger.by_visibility[key])} />
          ))}
          {ledger.retracted > 0 && <LegendRow label="retracted" count={formatCount(ledger.retracted)} />}
        </Legend>
      )}
    </KnowledgeTile>
  );
}

function KbPagesTile({ project, pages }: { project: string; pages: KnowledgeInventory["kb_pages"] }) {
  const total = pages.shared + pages.not_shared;
  return (
    <KnowledgeTile label="KB pages" to={`${project}?tab=kb`} tone="machines" icon={<BookIcon />}>
      <Value unit={`of ${formatCount(total)} shared`}>{pages.shared}</Value>
      {total === 0 ? (
        <p className="pk-tile-note">No page in the project&rsquo;s KB folder.</p>
      ) : (
        <Legend>
          <LegendRow tone="done" label="shared" count={formatCount(pages.shared)} />
          <LegendRow label="not shared" count={formatCount(pages.not_shared)} />
        </Legend>
      )}
    </KnowledgeTile>
  );
}

function MemoryTile({ data }: { data: KnowledgeInventory }) {
  const sum = (pick: (row: KnowledgeInventory["memory"][number]) => number) =>
    data.memory.reduce((a, row) => a + pick(row), 0);
  const total = sum((row) => row.total);
  const pending = sum((row) => row.pending);
  const skipped = sum((row) => row.skipped);
  // In the filter's order, the kinds the project has.
  const rows = MEMORY_KINDS.flatMap((kind) => {
    const row = data.memory.find((entry) => entry.kind === kind);
    return row ? [{ kind, total: row.total }] : [];
  });
  return (
    <KnowledgeTile label="Memory chunks" tone="neutral" icon={<ChipIcon />}>
      <Value>{total}</Value>
      {total === 0 ? (
        <p className="pk-tile-note">
          No memory yet: chunks are cut as sessions run, tasks finish and entries are written.
        </p>
      ) : (
        <>
          <KindBars rows={rows} />
          {(pending > 0 || skipped > 0) && (
            <p className="pk-tile-facts">
              {pending > 0 && (
                <span>
                  <b>{formatCount(pending)}</b> waiting for the worker
                </span>
              )}
              {skipped > 0 && (
                <span>
                  <b>{formatCount(skipped)}</b> skipped by search
                </span>
              )}
            </p>
          )}
        </>
      )}
    </KnowledgeTile>
  );
}

/**
 * Counts of everything Beacon keeps for the project: tasks (a ring), the ledger, the KB pages and the
 * memory chunks (a bar per kind). On a phone the tiles are a strip that scrolls sideways, memory
 * first (it is what the explorer under it lists). Sessions are not counted here: the project page
 * lists them.
 */
export function InventoryTiles({ slug }: { slug: string }) {
  const phone = useIsMobile();
  const query = useKnowledgeInventory(slug);
  const data = query.data;
  const project = `/projects/${encodeURIComponent(slug)}`;

  if (query.error && !data) {
    return (
      <PageError title="Could not count what Beacon keeps" error={query.error} tone="waiting" onRetry={() => void query.refetch()}>
        The explorer below still works.
      </PageError>
    );
  }
  if (!data) {
    return <Skeleton kind="tile" count={4} label="Loading what Beacon keeps" className="pk-tiles" />;
  }

  const tiles: ReactNode[] = [
    <TasksTile key="tasks" slug={slug} byStatus={data.tasks.by_status} />,
    <LedgerTile key="ledger" project={project} ledger={data.ledger} />,
    <KbPagesTile key="kb" project={project} pages={data.kb_pages} />,
  ];
  const memory = <MemoryTile key="memory" data={data} />;
  return (
    <>
      {/* The strip scrolls sideways on a phone, so a keyboard must be able to reach it. */}
      <div
        className="pk-tiles"
        {...(phone ? { role: "group", "aria-label": "What Beacon keeps", tabIndex: 0 } : {})}
      >
        {phone ? [memory, ...tiles] : [...tiles, memory]}
      </div>
      {!data.embedding_enabled && (
        <Callout tone="idle" title="Embeddings are off">
          Chunks stay pending and search matches words only. Set <code>BEACON_AI_EMBED_MODEL</code> to turn them on.
        </Callout>
      )}
      {data.memory_without_project > 0 && (
        <p className="pk-tile-note">
          Besides these, {formatCount(data.memory_without_project)} chunk
          {data.memory_without_project === 1 ? " belongs" : "s belong"} to no project (chat summaries): counted
          here, not listed.
        </p>
      )}
    </>
  );
}
