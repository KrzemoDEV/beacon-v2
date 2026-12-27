import { useSearchParams } from "react-router";
import type { PullList, PullState } from "../api/client";
import { AlertIcon } from "../components/icons";
import { PullRow } from "../components/pulls/PullRow";
import { PullRequestIcon } from "../components/review/icons";
import { useUrlChoice } from "../components/sessions/useUrlChoice";
import { PageError } from "../components/shell";
import { ProjectFilter } from "../components/tasks/ProjectFilter";
import { Callout, Card, EmptyState, SegmentedTabs, Skeleton } from "../components/ui";
import { countPulls, projectChoices, PULL_STATES, repoName, usePulls } from "../pulls";
import { useProjects } from "../queries";
import { ago } from "../sessions";
import { NO_PROJECT, useNow } from "../tasks";
import { useIsMobile } from "../useIsMobile";

const LABELS: Record<PullState, string> = { open: "Open", merged: "Merged", closed: "Closed" };

/**
 * Pull requests: every one the GitHub App can see, whether or not a project or a task has to do with
 * it, newest update first. Open ones first (a tab per state), one project at a time if you like; both
 * choices are in the address. A repository that cannot be read is named, never silently missing.
 */
export function PullsView() {
  const phone = useIsMobile();
  const now = useNow();
  const [params, setParams] = useSearchParams();
  const [state, setState] = useUrlChoice("state", PULL_STATES, "open");
  const projects = useProjects().data;
  const wanted = params.get("project") ?? "";
  const project = projects?.find((p) => p.slug === wanted);
  const projectId = wanted === NO_PROJECT ? null : project?.project_id;
  const query = usePulls({ state, projectId });
  const list = query.data;

  function chooseProject(value: string) {
    const next = new URLSearchParams(params);
    if (value === "") next.delete("project");
    else next.set("project", value);
    setParams(next, { replace: true });
  }

  const slugOf = new Map(projects?.map((p) => [p.project_id, p.slug]));
  const counts = list?.counts ?? [];
  const choices = projectChoices(counts, state, projects ?? []);
  const chosen = projectId === undefined ? "" : wanted;
  // The project looked at stays in its own filter when this state has nothing of it.
  if (!choices.some((c) => c.value === chosen)) {
    choices.push({ value: chosen, label: chosen === NO_PROJECT ? "No project" : chosen, count: 0 });
  }

  return (
    <section className="pl-page">
      {query.error && (
        <PageError title="Could not load pull requests" error={query.error} onRetry={() => void query.refetch()}>
          {list ? "The list below is from the last time it loaded." : undefined}
        </PageError>
      )}
      {query.isPending && <Skeleton kind={phone ? "card" : "row"} count={5} label="Loading pull requests" announce />}

      {list && (
        <>
          {!list.github_enabled && (
            <Callout tone="idle" level={2} icon={<AlertIcon />} title="GitHub is off">
              Beacon reads pull requests through its GitHub App: set BEACON_GITHUB_ENABLED and the App (docs/github.md).
            </Callout>
          )}
          {list.unreachable.length > 0 && <Unreachable repos={list.unreachable} />}

          <div className="pl-toolbar">
            <SegmentedTabs
              label="State"
              fill={phone}
              value={state}
              onChange={(value) => setState(PULL_STATES.find((s) => s === value) ?? "open")}
              items={PULL_STATES.map((s) => ({ value: s, label: LABELS[s], count: countPulls(counts, s, projectId) }))}
            />
            <ProjectFilter choices={choices} value={chosen} onChange={chooseProject} phone={phone} />
            {list.checked_at && list.github_enabled && (
              <p className="pl-hint">
                Read from GitHub <time dateTime={list.checked_at}>{ago(list.checked_at, now)} ago</time>
              </p>
            )}
          </div>

          {list.pulls.length === 0 ? (
            <Card>
              <EmptyState icon={<PullRequestIcon />} title={`No ${state} pull requests`}>
                {chosen !== ""
                  ? "None in this project. Choose another, or all projects."
                  : "They appear here once the worker has read the repositories the GitHub App is installed on."}
              </EmptyState>
            </Card>
          ) : (
            <ul className="pl-list" aria-label={`${LABELS[state]} pull requests`}>
              {list.pulls.map((pull) => (
                <PullRow key={pull.pull_id} pull={pull} slug={pull.project_id === null ? undefined : slugOf.get(pull.project_id)} now={now} />
              ))}
            </ul>
          )}
          {list.more && <p className="pl-hint">Only the {list.pulls.length} updated last are shown. Choose a project to see its own.</p>}
        </>
      )}
    </section>
  );
}

/** The repositories whose pull requests are missing from the list, and why. */
function Unreachable({ repos }: { repos: PullList["unreachable"] }) {
  return (
    <Callout
      tone="waiting"
      level={2}
      icon={<AlertIcon />}
      title={repos.length === 1 ? "One repository cannot be read" : `${repos.length} repositories cannot be read`}
    >
      {repos.length === 1 ? "Its" : "Their"} pull requests are missing or out of date here.
      <ul className="pl-unreachable">
        {repos.map(({ repo, reason }) => (
          <li key={repo}>
            <b>{repoName(repo)}</b>: {reason}
          </li>
        ))}
      </ul>
    </Callout>
  );
}
