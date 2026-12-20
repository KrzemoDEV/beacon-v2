import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { BoardIcon, PlusIcon } from "../components/icons";
import { PageError } from "../components/shell";
import { ProjectFilter, type ProjectChoice } from "../components/tasks/ProjectFilter";
import { TaskFilters } from "../components/tasks/TaskFilters";
import { TaskCard } from "../components/tasks/TaskCard";
import { TaskLane } from "../components/tasks/TaskLane";
import { Button, Card, EmptyState, Lamp, SegmentedTabs, Skeleton } from "../components/ui";
import { TaskForm } from "../components/TaskForm";
import { TopbarActions } from "../components/TopbarActions";
import { useProjects, useSessions } from "../queries";
import {
  CLOSED_VISIBLE,
  LANES,
  closedSummary,
  createdWindow,
  filterByProject,
  groupByLane,
  laneTotals,
  NO_PROJECT,
  projectTotals,
  readRange,
  readSort,
  statusCounts,
  statusTotal,
  useNow,
  useTaskCounts,
  useTasks,
  waitingOn,
  type Column,
} from "../tasks";
import { useIsMobile } from "../useIsMobile";

const LANE_IDS = LANES.map((lane) => lane.id);

/**
 * Tasks: four lanes (Queued, Active, Review, Closed) of cards, with the true count of each lane from
 * the server, a project filter and the page's one yellow action, New task. A phone shows one lane at a
 * time behind lane tabs and opens on Review while a task waits for you. The filter and the lane are in
 * the address.
 */
export function TasksView() {
  const phone = useIsMobile();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const sort = readSort(params);
  const range = readRange(params);
  const created = createdWindow(range);
  const query = useTasks(created);
  const counts = useTaskCounts(created).data;
  const sessions = new Map(useSessions().data?.map((s) => [s.session_id, s]));
  const projects = useProjects().data ?? [];
  const now = useNow();
  const [creating, setCreating] = useState(false);
  const [showOlder, setShowOlder] = useState(false);
  const tasks = query.data ?? [];

  // The project filter: only projects that have tasks (from the server's counts, so a project whose
  // tasks are all older than the list's cap is still offered; from the list when the counts did not
  // come), "All projects" first. An unknown value in the address is ignored.
  const perProject = projectTotals(counts, tasks);
  const choices: ProjectChoice[] = [{ value: "", label: "All projects", count: perProject.reduce((sum, p) => sum + p.count, 0) }];
  for (const { projectId, count } of perProject) {
    if (projectId === null) {
      choices.push({ value: NO_PROJECT, label: "No project", count });
      continue;
    }
    const project = projects.find((p) => p.project_id === projectId);
    if (project) choices.push({ value: project.slug, label: project.slug, count });
  }
  const wanted = params.get("project") ?? "";
  const chosen = choices.find((c) => c.value === wanted) ?? choices[0];
  const filterId =
    chosen.value === ""
      ? undefined
      : chosen.value === NO_PROJECT
        ? null
        : projects.find((p) => p.slug === chosen.value)?.project_id;

  const lanes = groupByLane(filterByProject(tasks, filterId), sort, (id) => projects.find((p) => p.project_id === id)?.slug);
  const byId = new Map(tasks.map((t) => [t.task_id, t]));
  const by = counts ? statusCounts(counts, filterId) : undefined;
  // The server's totals when it has sent them, else what the list holds.
  const totals = by ? laneTotals(by) : { queued: lanes.queued.length, active: lanes.active.length, review: lanes.review.length, closed: lanes.closed.length };
  const blocked = by ? by.blocked : lanes.active.filter((t) => t.status === "blocked").length;

  const laneParam = params.get("lane");
  const defaultLane: Column = totals.review > 0 ? "review" : "active";
  const lane: Column = LANE_IDS.find((id) => id === laneParam) ?? defaultLane;

  function update(key: string, value: string | null) {
    const next = new URLSearchParams(params);
    if (value === null || value === "") next.delete(key);
    else next.set(key, value);
    // A filter is not navigation: the browser's Back leaves the page, not the last filter.
    setParams(next, { replace: true });
  }

  function updateRange({ from, to }: { from: string; to: string }) {
    const next = new URLSearchParams(params);
    for (const [key, value] of [["from", from], ["to", to]]) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next, { replace: true });
  }

  const windowed = created.created_from !== undefined || created.created_to !== undefined;
  // An empty window is a filter that matched nothing, not an empty board.
  const nothingYet =
    !windowed && query.data !== undefined && tasks.length === 0 && (counts === undefined || statusTotal(counts.by_status) === 0);

  const newTask = (
    <Button variant="primary" size={phone ? "lg" : "md"} icon={<PlusIcon />} aria-label="New task" onClick={() => setCreating(true)}>
      {phone ? "New" : "New task"}
    </Button>
  );

  const olderClosed = lanes.closed.slice(CLOSED_VISIBLE);
  const olderTotal = Math.max(0, totals.closed - CLOSED_VISIBLE);
  const closedShown = showOlder ? lanes.closed : lanes.closed.slice(0, CLOSED_VISIBLE);

  function renderLane(id: Column) {
    const meta = LANES.find((l) => l.id === id)!;
    const items = id === "closed" ? closedShown : lanes[id];
    return (
      <TaskLane
        key={id}
        title={meta.title}
        subtitle={id === "active" && blocked > 0 ? `${meta.subtitle} · ${blocked} blocked` : meta.subtitle}
        tone={meta.tone}
        count={totals[id]}
        empty={meta.empty}
        isEmpty={items.length === 0}
        footer={
          id === "closed" && olderTotal > 0 ? (
            <div className="tk-lane-foot">
              <p>
                {olderTotal} older{by ? ` · ${closedSummary(by, lanes.closed.slice(0, CLOSED_VISIBLE))}` : ""}
                {showOlder && olderClosed.length < olderTotal && (
                  <span className="tk-lane-cap"> The board holds the newest {lanes.closed.length} closed tasks.</span>
                )}
              </p>
              <Button
                variant="link"
                size={phone ? "lg" : "sm"}
                aria-expanded={showOlder}
                onClick={() => setShowOlder(!showOlder)}
              >
                {showOlder ? "Hide" : "Show"}
                <span className="visually-hidden"> {olderTotal} older closed tasks</span>
              </Button>
            </div>
          ) : undefined
        }
      >
        {items.map((task) => (
          <TaskCard
            key={task.task_id}
            task={task}
            now={now}
            session={task.assignment ? sessions.get(task.assignment.session_id) : undefined}
            slug={task.project_id ? projects.find((p) => p.project_id === task.project_id)?.slug : undefined}
            waitingOn={waitingOn(task, byId)}
            onAssigned={() => undefined}
          />
        ))}
      </TaskLane>
    );
  }

  // The phone's teaser: the other lane that needs you (Review or Active), one line, one tap.
  const teaserLane: Column | null = lane === "review" ? "active" : lane === "active" ? "review" : null;
  const teaserTasks = teaserLane ? lanes[teaserLane] : [];
  const teaser = teaserLane && totals[teaserLane] > 0 ? LANES.find((l) => l.id === teaserLane)! : null;
  const teaserHead = teaserLane === "active" ? (lanes.active.find((t) => t.status === "blocked") ?? lanes.active[0]) : teaserTasks[0];

  return (
    <section className="tk-page">
      {!nothingYet && !query.isPending && <TopbarActions>{newTask}</TopbarActions>}

      {query.error && (
        <PageError title="Could not load tasks" error={query.error} onRetry={() => void query.refetch()}>
          {query.data ? "The board below is from the last time it loaded." : undefined}
        </PageError>
      )}

      {query.isPending && <Skeleton kind="card" count={4} label="Loading tasks" announce className="tk-skeleton" />}

      {nothingYet && (
        <Card>
          <EmptyState tone="tasks" icon={<BoardIcon />} title="No tasks yet" actions={newTask}>
            Create one and assign it to a running session: it starts with the brief you write.
          </EmptyState>
        </Card>
      )}

      {query.data && !nothingYet && (
        <>
          <div className="tk-toolbar">
            <ProjectFilter choices={choices} value={chosen.value} onChange={(value) => update("project", value)} phone={phone} />
            <TaskFilters sort={sort} range={range} onSort={(value) => update("sort", value === "created" ? null : value)} onRange={updateRange} phone={phone} />
            {!phone && <p className="tk-hint">A card opens its task · newest first, then by priority</p>}
          </div>
          {phone ? (
            <>
              <SegmentedTabs
                label="Lane"
                fill
                value={lane}
                onChange={(value) => update("lane", value === defaultLane ? null : value)}
                items={LANES.map((l) => ({
                  value: l.id,
                  label: l.title,
                  count: totals[l.id],
                  tone: l.id === "review" ? "waiting" : l.tone,
                }))}
              />
              <p className="tk-lane-lead">{LANES.find((l) => l.id === lane)!.subtitle}</p>
              {renderLane(lane)}
              {teaser && teaserLane && (
                <button type="button" className="tk-teaser" onClick={() => update("lane", teaserLane === defaultLane ? null : teaserLane)}>
                  <Lamp tone={teaserLane === "active" && blocked > 0 ? "waiting" : teaser.tone} halo />
                  <span className="tk-teaser-text">
                    <b>
                      {teaser.title} · {totals[teaserLane]}
                    </b>
                    {teaserLane === "active" && blocked > 0 && ` · ${blocked} blocked`}
                    {teaserHead && <>: {teaserHead.title}</>}
                  </span>
                  <span className="tk-teaser-go" aria-hidden="true">
                    ›
                  </span>
                </button>
              )}
            </>
          ) : (
            <div className="tk-lanes">{LANES.map((l) => renderLane(l.id))}</div>
          )}
        </>
      )}

      {creating && (
        <TaskForm
          onDone={(task) => {
            setCreating(false);
            void navigate(`/tasks/${encodeURIComponent(task.task_id)}`);
          }}
          onCancel={() => setCreating(false)}
        />
      )}
    </section>
  );
}
