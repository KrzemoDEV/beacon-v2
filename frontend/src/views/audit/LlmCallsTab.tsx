import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useOutletContext, useSearchParams, type To } from "react-router";
import type { LlmCallStatus, LlmStatus, LlmWindow } from "../../api/llm";
import { LlmCallRow } from "../../components/audit/LlmCallRow";
import { GlobeIcon, RefreshIcon, SignalIcon } from "../../components/icons";
import { PageError } from "../../components/shell";
import {
  BackLink,
  Button,
  Callout,
  Card,
  EmptyState,
  LinkButton,
  SectionHeader,
  SegmentedTabs,
  Select,
  Skeleton,
} from "../../components/ui";
import {
  DEFAULT_LLM_WINDOW,
  LLM_WINDOWS,
  useLlmCalls,
  useLlmStatus,
  useRefreshLlm,
  useRetryLlmStatus,
} from "../../llm";
import { formatClock, webHref } from "../../llmFormat";
import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import type { AuditOutletContext } from "../AuditView";
import { LlmCallPanel } from "./LlmCallPanel";
import { LlmSummaryTiles } from "./LlmSummaryTiles";

// Every cell of a call (model, caller, route, prompt text ...) was written by a client of the
// model proxy or by a model: it is data. It is only ever rendered as React text, never as markup,
// and a link is only made from an http(s) address (webHref).

const number = new Intl.NumberFormat("en-GB");

/** Audit -> LLM calls: the calls a Phoenix server traced, read only. */
export function LlmCallsTab() {
  const status = useLlmStatus();
  const retry = useRetryLlmStatus();
  const phone = useIsMobile();

  // A status that failed after one had loaded keeps showing the last one: the data is still good.
  if (status.isPending) {
    return phone ? <LlmSkeleton phone /> : <LlmSkeleton />;
  }
  if (!status.data) {
    return (
      <Frame>
        <PageError
          title="Could not load the tracing status"
          error={status.error}
          onRetry={() => retry.mutate()}
        />
      </Frame>
    );
  }
  if (!status.data.configured) {
    return (
      <Frame surface>
        <EmptyState icon={<SignalIcon />} title="LLM tracing is off">
          Set BEACON_PHOENIX_URL to a Phoenix server and restart Beacon, and every model call is
          listed here. See docs/observability.md.
        </EmptyState>
      </Frame>
    );
  }
  if (status.data.reachable === false) {
    return <Unreachable status={status.data} />;
  }
  return (
    <>
      {status.isError && (
        <PageError
          tone="waiting"
          title="Could not refresh the tracing status"
          error={status.error}
          onRetry={() => retry.mutate()}
        >
          What is shown is from the last time it answered.
        </PageError>
      )}
      <Calls status={status.data} />
    </>
  );
}

/**
 * The tab's card for the states that have no calls: a desktop head, and the state under it. On a
 * phone a callout is its own surface (`surface` false); an empty state needs one.
 */
function Frame({
  children,
  caption,
  surface = false,
}: {
  children: ReactNode;
  caption?: string;
  surface?: boolean;
}) {
  const phone = useIsMobile();
  if (phone) return surface ? <Card>{children}</Card> : <>{children}</>;
  return (
    <Card as="section" flush aria-labelledby="llm-title">
      <SectionHeader id="llm-title" tone="neutral" icon={<SignalIcon />} title="LLM calls" caption={caption} />
      <div className="audit-body-pad">{children}</div>
    </Card>
  );
}

function LlmSkeleton({ phone = false }: { phone?: boolean }) {
  return (
    <div className="audit-llm">
      <Skeleton kind="tile" count={5} className="audit-kpis" label="Loading LLM calls" announce />
      <Skeleton kind={phone ? "card" : "row"} count={5} label="Loading the calls" />
    </div>
  );
}

// --- Phoenix did not answer ------------------------------------------------------------------

function Unreachable({ status }: { status: LlmStatus }) {
  const retry = useRetryLlmStatus();
  const size = useIsMobile() ? "lg" : "sm";
  const href = webHref(status.browse_url);
  const caption = ["Traced by Phoenix", status.project && `project ${status.project}`]
    .filter(Boolean)
    .join(" · ");
  return (
    <Frame caption={caption}>
      <Callout
        tone="error"
        title="LLM tracing is unreachable"
        icon={<SignalIcon />}
        alert
        actions={
          <>
            <Button
              variant="primary"
              size={size}
              icon={<RefreshIcon />}
              loading={retry.isPending}
              onClick={() => retry.mutate()}
            >
              Retry
            </Button>
            {href && (
              <LinkButton size={size} href={href} target="_blank" icon={<GlobeIcon />}>
                Open Phoenix
              </LinkButton>
            )}
          </>
        }
      >
        {status.detail ?? "The tracing server did not answer."}
      </Callout>
      {retry.isError && (
        <PageError title="Could not check again" error={retry.error} />
      )}
      {status.checked_at && <CheckedAgo at={status.checked_at} />}
    </Frame>
  );
}

/** "Checked 12 s ago.", kept current. */
function CheckedAgo({ at }: { at: string }) {
  const now = useNow(5_000);
  return <p className="audit-hint audit-checked">Checked {ago(at, now)} ago.</p>;
}

// --- Phoenix answers: the tiles and the calls -----------------------------------------------------

const STATUS_FILTERS: { value: "all" | LlmCallStatus; label: string; tone: "neutral" | "error" | "idle" | "done" }[] = [
  { value: "all", label: "All", tone: "neutral" },
  { value: "error", label: "Errors", tone: "error" },
  { value: "unknown", label: "Unknown", tone: "idle" },
  { value: "ok", label: "OK", tone: "done" },
];

/** The status filter of the address (`?status=error`); anything else is "all". */
function readStatus(params: URLSearchParams): "all" | LlmCallStatus {
  const wanted = params.get("status");
  return STATUS_FILTERS.find((option) => option.value === wanted)?.value ?? "all";
}

function readWindow(params: URLSearchParams): LlmWindow {
  const wanted = params.get("window");
  return LLM_WINDOWS.find((option) => option.value === wanted)?.value ?? DEFAULT_LLM_WINDOW;
}

function Calls({ status }: { status: LlmStatus }) {
  const phone = useIsMobile();
  const now = useNow(30_000);
  const { toolbar } = useOutletContext<AuditOutletContext>();
  const [params, setParams] = useSearchParams();
  const range = readWindow(params);
  const callId = params.get("call");
  const calls = useLlmCalls();
  const refresh = useRefreshLlm();
  const filter = readStatus(params);
  // The links of the rows, to return the focus to the one whose call is closed.
  const rows = useRef(new Map<string, HTMLAnchorElement>());
  // When a call closes (its panel's Close, Esc, the phone's back link, Back) the focus goes to its
  // row, which is on screen again by then.
  const openedBefore = useRef<string | null>(null);
  useEffect(() => {
    if (callId === null && openedBefore.current !== null) rows.current.get(openedBefore.current)?.focus();
    openedBefore.current = callId;
  }, [callId]);

  const loaded = calls.data?.pages.flatMap((page) => page.calls) ?? [];
  const shown = filter === "all" ? loaded : loaded.filter((call) => call.status === filter);

  // The address keeps the window and the open call; each link to a call keeps the window.
  const addressWith = (change: (next: URLSearchParams) => void, replace = false) => {
    const next = new URLSearchParams(params);
    change(next);
    setParams(next, { replace });
  };
  const callTo = (spanId: string): To => {
    const next = new URLSearchParams(params);
    next.set("call", spanId);
    return { search: `?${next}` };
  };
  const listTo: To = (() => {
    const next = new URLSearchParams(params);
    next.delete("call");
    return { search: next.size > 0 ? `?${next}` : "" };
  })();
  // Replaces the entry of the open call: Back does not reopen what was just closed.
  const closeCall = () => addressWith((next) => next.delete("call"), true);

  // On a phone an opened call is a page of its own, under a back link.
  if (phone && callId) {
    return (
      <>
        <BackLink to={listTo} replace>
          LLM calls
        </BackLink>
        <LlmCallPanel key={callId} spanId={callId} />
      </>
    );
  }

  const windowChoice = (
    <Select
      label="Window"
      block={phone}
      value={range}
      options={LLM_WINDOWS.map(({ value, label }) => ({ value, label }))}
      onChange={(value) => addressWith((next) => next.set("window", value), true)}
    />
  );
  const filters = (
    <SegmentedTabs
      label="Call status"
      fill={phone}
      value={filter}
      onChange={(value) =>
        addressWith((next) => (value === "all" ? next.delete("status") : next.set("status", value)), true)
      }
      items={STATUS_FILTERS}
    />
  );
  const refreshButton = (variant: "ghost" | "secondary") => (
    <Button
      variant={variant}
      size={phone ? "lg" : "sm"}
      icon={<RefreshIcon />}
      loading={calls.isFetching && !calls.isFetchingNextPage}
      onClick={() => void refresh()}
    >
      Refresh
    </Button>
  );

  // A reachable server with something to say (the project has no calls yet): a note, not an error.
  const note = status.detail && <p className="audit-hint">{status.detail}</p>;

  // Not one call yet (not only none that match): zeros in the tiles would say nothing, so the
  // empty state is the page, with the way to look again.
  if (calls.isSuccess && loaded.length === 0) {
    return (
      <Frame surface caption="Traced by Phoenix · newest first · prompts are data">
        <EmptyState icon={<SignalIcon />} title="No LLM calls traced yet" actions={refreshButton("secondary")}>
          Phoenix is reachable{status.project ? ` (project ${status.project})` : ""} but has no calls. Make a call
          through the model proxy, then refresh.
        </EmptyState>
        {note}
      </Frame>
    );
  }

  const list = calls.isPending ? (
    <div className="audit-body-pad">
      <Skeleton kind={phone ? "card" : "row"} count={5} label="Loading the calls" announce />
    </div>
  ) : calls.isError && loaded.length === 0 ? (
    <div className="audit-body-pad">
      <PageError title="Could not load the calls" error={calls.error} onRetry={() => void calls.refetch()} />
    </div>
  ) : shown.length === 0 ? (
    <div className="audit-body-pad">
      <EmptyState
        size="sm"
        live
        title="No calls with this status are loaded"
        actions={
          calls.hasNextPage && (
            <Button size={phone ? "lg" : "sm"} onClick={() => void calls.fetchNextPage()}>
              Load older
            </Button>
          )
        }
      >
        {calls.hasNextPage ? "Older calls may have it: load them to look further." : "Pick another status."}
      </EmptyState>
    </div>
  ) : (
    <ul className="audit-call-list" aria-label="LLM calls" data-layout={phone ? "card" : "row"}>
      {shown.map((call) => (
        <LlmCallRow
          key={call.span_id}
          call={call}
          to={callTo(call.span_id)}
          layout={phone ? "card" : "row"}
          selected={call.span_id === callId}
          now={now}
          linkRef={(link) => {
            if (link) rows.current.set(call.span_id, link);
            else rows.current.delete(call.span_id);
          }}
        />
      ))}
    </ul>
  );

  const hasRows = loaded.length > 0;
  const more = calls.hasNextPage && (
    <div className={phone ? "audit-more" : undefined}>
      <Button
        variant="secondary"
        size={phone ? "lg" : "sm"}
        loading={calls.isFetchingNextPage}
        onClick={() => void calls.fetchNextPage()}
      >
        Load older
      </Button>
      {calls.isFetchNextPageError && (
        <p role="alert" className="audit-more-error">
          Could not load older calls: {calls.error?.message}
        </p>
      )}
    </div>
  );

  return (
    <div className="audit-llm">
      {toolbar && createPortal(windowChoice, toolbar)}
      <LlmSummaryTiles range={range} status={status} callTo={callTo} />
      {phone ? (
        <div className="audit-stack">
          {filters}
          {hasRows && (
            <div className="audit-meta-row">
              <span role="status">
                <b>{number.format(loaded.length)}</b> loaded
                {status.project && (
                  <>
                    {" "}
                    · project <b>{status.project}</b>
                  </>
                )}
              </span>
              {refreshButton("ghost")}
            </div>
          )}
          {note}
          {list}
          {more}
        </div>
      ) : (
        <div className="audit-split" data-open={callId || undefined}>
          <Card as="section" flush aria-labelledby="llm-title">
            <SectionHeader
              id="llm-title"
              tone="neutral"
              icon={<SignalIcon />}
              title="LLM calls"
              caption="Traced by Phoenix · newest first · prompts are data"
              end={hasRows && refreshButton("ghost")}
            />
            {note}
            {hasRows && <div className="audit-toolbar">{filters}</div>}
            {hasRows && <CallHead />}
            {list}
            {hasRows && (
              <div className="audit-foot">
                <span className="audit-foot-text" role="status">
                  <b>{number.format(loaded.length)}</b> loaded · oldest{" "}
                  {formatClock(loaded[loaded.length - 1].started_at)}
                </span>
                {more}
              </div>
            )}
          </Card>
          {callId && <LlmCallPanel key={callId} spanId={callId} onClose={closeCall} />}
        </div>
      )}
    </div>
  );
}

/** The column names above the desktop rows. They repeat what each row's link says, so they are decoration. */
function CallHead() {
  return (
    <div className="audit-call-head" aria-hidden="true">
      <span>Status</span>
      <span>Time</span>
      <span>Model · caller</span>
      <span>Tokens in → out</span>
      <span>Cost</span>
      <span>Duration</span>
    </div>
  );
}
