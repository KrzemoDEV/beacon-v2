import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { AcceptFold, ReviewAside } from "../../components/reviewQueue/Explainers";
import { ReviewCard, type Decided } from "../../components/reviewQueue/ReviewCard";
import { AdrsToWrite } from "../../components/reviewQueue/AdrsToWrite";
import { CheckIcon, CheckSquareIcon, FolderIcon } from "../../components/icons";
import { PageError } from "../../components/shell/PageError";
import {
  Button,
  Callout,
  Card,
  EmptyState,
  LinkButton,
  SectionCount,
  SectionHeader,
  Select,
  Skeleton,
} from "../../components/ui";
import { useReviewQueue } from "../../ledger";
import { useProjects } from "../../queries";
import { ALL_PROJECTS, inProject, projectOptions } from "../../reviewQueue";
import { useIsMobile } from "../../useIsMobile";

type Notice = { seq: number; reason: "decided" | "retracted" };

/**
 * The proposals waiting for a human, across the projects or in one.
 *
 * The Review page shows all of them with a project filter (`?project=` in the address); a
 * project's Review tab passes `project` (its slug) and gets the same cards without the filter
 * and the Project fact. A decision removes its card, and the focus goes to the card that took its
 * place (or to the section when it was the last), so a keyboard user can go on deciding.
 */
export function ReviewQueue({ project }: { project?: string }) {
  const phone = useIsMobile();
  const queue = useReviewQueue();
  const projects = useProjects();
  const [params, setParams] = useSearchParams();
  const filter = project ?? params.get("project") ?? ALL_PROJECTS;

  const all = queue.data;
  const items = useMemo(() => inProject(all ?? [], filter), [all, filter]);
  const options = useMemo(() => projectOptions(all ?? [], projects.data ?? [], filter), [all, projects.data, filter]);

  function chooseProject(slug: string) {
    const next = new URLSearchParams(params);
    if (slug === ALL_PROJECTS) next.delete("project");
    else next.set("project", slug);
    // Filtering is not navigation: the browser's Back leaves the page.
    setParams(next, { replace: true });
  }

  // --- after a decision -------------------------------------------------------------------
  const section = useRef<HTMLElement>(null);
  const phoneBody = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLUListElement>(null);
  // The card that left and where it stood, until the list has been read again without it.
  const leaving = useRef<{ id: string; index: number } | null>(null);
  const [announce, setAnnounce] = useState("");
  const [notice, setNotice] = useState<Notice | null>(null);

  function onDecided(decided: Decided) {
    const { item } = decided;
    leaving.current = { id: item.proposal.id, index: items.indexOf(item) };
    if (decided.kind === "verdict") {
      setNotice(null);
      setAnnounce(`${decided.verdict === "accept" ? "Accepted" : "Rejected"} #${item.proposal.seq} ${item.subject}.`);
    } else {
      // The notice is an alert: it is spoken once, by itself.
      setNotice({ seq: item.proposal.seq, reason: decided.reason });
      setAnnounce("");
    }
  }

  const ids = items.map((item) => item.proposal.id).join(",");
  useEffect(() => {
    const wanted = leaving.current;
    if (!wanted || ids.split(",").includes(wanted.id)) return;
    leaving.current = null;
    const cards = list.current?.querySelectorAll<HTMLElement>("[data-rq-card]");
    (cards?.[Math.min(wanted.index, (cards?.length ?? 1) - 1)] ?? section.current ?? phoneBody.current)?.focus();
  }, [ids]);

  // --- the pieces ---------------------------------------------------------------------------
  const count = items.length;
  const scope = project ?? (filter === ALL_PROJECTS ? null : filter);
  const intro =
    count === 0 ? (
      scope ? (
        <>No proposals in {scope} wait for you.</>
      ) : (
        "Decisions and conventions agents propose wait here for you."
      )
    ) : (
      <>
        <b>
          {count} {count === 1 ? "proposal" : "proposals"}
        </b>{" "}
        {scope ? `in ${scope} ` : ""}
        {count === 1 ? "waits" : "wait"} for you.
        {project ? (
          <>
            {" "}
            <Link className="rq-inline-link" to="/review">
              All projects: the Review page.
            </Link>
          </>
        ) : (
          " Accepting or rejecting appends a verdict; nothing is edited."
        )}
      </>
    );
  const caption = project
    ? `Proposals in ${project}. Only you accept or reject them.`
    : "Decisions and conventions agents proposed. Only you accept or reject them.";

  const filterSelect = !project && (
    <Select
      label="Project"
      title="Show proposals from"
      block={phone}
      value={filter}
      onChange={chooseProject}
      options={options}
      searchable
      footer={`${options.length - 1} ${options.length - 1 === 1 ? "project" : "projects"} · type to filter`}
    />
  );

  const body = queue.isPending ? (
    <Skeleton kind="card" count={3} label="Loading the review queue" announce />
  ) : queue.error && !all ? (
    <PageError title="Could not load the review queue" error={queue.error} onRetry={() => void queue.refetch()} />
  ) : items.length === 0 ? (
    all && all.length > 0 && scope ? (
      <EmptyState
        tone="accent"
        size="sm"
        live
        icon={<CheckIcon />}
        title={`Nothing waits in ${scope}`}
        actions={
          project ? (
            <LinkButton to="/review" variant="secondary" size={phone ? "lg" : "sm"}>
              Show all projects
            </LinkButton>
          ) : (
            <Button variant="secondary" size={phone ? "lg" : "sm"} onClick={() => chooseProject(ALL_PROJECTS)}>
              Show all projects
            </Button>
          )
        }
      >
        The other projects have proposals waiting.
      </EmptyState>
    ) : (
      <div className="rq-empty">
        <EmptyState
          tone="done"
          icon={<CheckIcon />}
          title="Nothing waits for review"
          actions={
            <LinkButton to="/projects" variant="secondary" size={phone ? "lg" : "md"} icon={<FolderIcon />}>
              Open projects
            </LinkButton>
          }
        >
          When an agent proposes a decision or a convention, it lands here and on its project&apos;s Review tab. You
          can also record a decision yourself in a project&apos;s Ledger.
        </EmptyState>
      </div>
    )
  ) : (
    <ul ref={list} className="rq-list">
      {items.map((item) => (
        <ReviewCard
          key={item.proposal.id}
          item={item}
          showProject={!project}
          phone={phone}
          onDecided={onDecided}
        />
      ))}
    </ul>
  );

  const noticeCallout = notice && (
    <Callout
      tone="idle"
      alert
      title={`#${notice.seq} was already ${notice.reason === "retracted" ? "retracted" : "decided"}`}
      actions={
        <Button variant="ghost" size={phone ? "lg" : "sm"} onClick={() => setNotice(null)}>
          Dismiss
        </Button>
      }
    >
      {notice.reason === "retracted"
        ? "Its author withdrew it before your click."
        : "Another tab or person decided it before your click."}{" "}
      The queue is up to date now.
    </Callout>
  );

  const live = (
    <p role="status" className="visually-hidden">
      {announce}
    </p>
  );

  if (phone) {
    return (
      <section className="rq-page" aria-label="Review queue">
        {live}
        {all && <p className="rq-intro">{intro}</p>}
        {!all && !queue.isPending && <p className="rq-intro">{caption}</p>}
        {filterSelect && all && all.length > 0 && <div className="rq-toolbar">{filterSelect}</div>}
        {noticeCallout}
        <div ref={phoneBody} tabIndex={-1} className="rq-phone-body">
          {body}
        </div>
        <AdrsToWrite project={scope} />
        <AcceptFold />
        <p className="rq-foot">
          <CheckSquareIcon />
          Agents propose · only you decide
        </p>
      </section>
    );
  }

  return (
    <section className="rq-page" aria-label="Review queue">
      {live}
      <div className="rq-layout">
        {/* The main column: the proposals, then the ADRs they led to (their editor needs the width). */}
        <div className="rq-main">
          <Card as="section" flush aria-labelledby="rq-title" tabIndex={-1} ref={section} className="rq-section">
            <SectionHeader
              tone="accent"
              id="rq-title"
              title="Waiting for you"
              caption={caption}
              icon={<CheckSquareIcon />}
              end={all ? <SectionCount>{count}</SectionCount> : undefined}
            />
            {filterSelect && all && all.length > 0 && (
              <div className="rq-toolbar">
                {filterSelect}
                <p className="rq-once">One card per subject</p>
              </div>
            )}
            <div className="rq-section-body">
              {noticeCallout}
              {body}
            </div>
          </Card>
          <AdrsToWrite project={scope} />
        </div>
        <ReviewAside />
      </div>
    </section>
  );
}
