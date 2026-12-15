import { useMemo, useRef, useState } from "react";
import type { SessionDetail } from "../../api/client";
import { collapseToolPairs, groupTurns } from "../../eventText";
import { useSessionEvents } from "../../sessionQueries";
import { useIsMobile } from "../../useIsMobile";
import { PulseIcon } from "../icons";
import { PageError } from "../shell";
import { Button, EmptyState, SectionHeader, SegmentedTabs, Skeleton } from "../ui";
import { SessionSection } from "./SessionSection";
import { StepRow } from "./StepRow";
import { TurnCard } from "./TurnCard";

type View = "turns" | "all";

/**
 * What the session did: by default grouped by turns (a prompt opens one, the answer closes it;
 * the current turn is open), or "All events" as the flat newest-first list. The newest turns come
 * with the page and "Show older turns" loads more, so a long session is not read in one go.
 */
export function ActivityCard({ session }: { session: SessionDetail }) {
  const mobile = useIsMobile();
  const [view, setView] = useState<View>("turns");
  const query = useSessionEvents(session.session_id);
  const body = useRef<HTMLDivElement>(null);

  const events = useMemo(() => query.data?.pages.flatMap((page) => page.events) ?? [], [query.data]);
  const steps = useMemo(() => collapseToolPairs(events), [events]);
  const activity = useMemo(() => groupTurns(steps, { complete: !query.hasNextPage }), [steps, query.hasNextPage]);

  const tabs = (
    <SegmentedTabs
      label="Activity view"
      value={view}
      onChange={(value) => setView(value as View)}
      fill={mobile}
      items={[
        { value: "turns", label: "Turns", count: session.turn_count },
        { value: "all", label: "All events", count: session.event_count },
      ]}
    />
  );

  function showOlder() {
    void query.fetchNextPage().then((result) => {
      // The button is gone once nothing older is left: keep the focus in the card.
      if (!result.hasNextPage) body.current?.focus();
    });
  }

  let content;
  if (query.error && !query.data) {
    content = (
      <PageError title="Could not load the activity" error={query.error} onRetry={() => void query.refetch()} />
    );
  } else if (!query.data) {
    content = <Skeleton kind="row" count={4} label="Loading the activity" />;
  } else if (events.length === 0) {
    content = (
      <EmptyState size="sm" title="No activity yet">
        This session has not sent an event. Its steps appear here as it works.
      </EmptyState>
    );
  } else if (view === "turns") {
    content = (
      <>
        {activity.turns.map((turn, index) => (
          <TurnCard
            key={turn.prompt?.event_id ?? "earlier"}
            turn={turn}
            newest={index === 0}
            session={session}
            startsOpen={index === 0 || !mobile}
            narrow={mobile}
          />
        ))}
        {activity.before.length > 0 && (
          <ol className="sess-steps sess-steps-before" aria-label="Before the first prompt">
            {activity.before.map((step) => (
              <StepRow key={step.event_id} step={step} cwd={session.cwd} narrow={mobile} />
            ))}
          </ol>
        )}
      </>
    );
  } else {
    content = (
      <ol className="sess-steps sess-steps-flat" aria-label="All events, newest first">
        {steps.map((step) => (
          <StepRow key={step.event_id} step={step} cwd={session.cwd} narrow={mobile} />
        ))}
      </ol>
    );
  }

  return (
    <SessionSection
      id="activity-title"
      flat={mobile}
      className="sess-activity"
      header={
        <SectionHeader
          id="activity-title"
          tone="sessions"
          icon={<PulseIcon />}
          title="Activity"
          end={
            mobile ? (
              <span className="sess-phone-note">
                {session.event_count} {session.event_count === 1 ? "event" : "events"}
              </span>
            ) : (
              tabs
            )
          }
        />
      }
    >
      {mobile && tabs}
      <div ref={body} tabIndex={-1} className="sess-activity-body">
        {content}
        {query.isFetchNextPageError && (
          <p role="alert" className="sess-more-error">
            Could not load older activity: {query.error?.message}
          </p>
        )}
        {query.hasNextPage && (
          <div className="sess-more">
            <Button loading={query.isFetchingNextPage} onClick={showOlder} size={mobile ? "lg" : "md"}>
              {view === "turns" ? "Show older turns" : "Show older events"}
            </Button>
          </div>
        )}
      </div>
    </SessionSection>
  );
}
