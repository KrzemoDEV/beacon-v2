import { useEffect, useId, useRef } from "react";
import { useLocation, useNavigate } from "react-router";
import type { LlmCallDetail, LlmMessage } from "../../api/llm";
import { LlmMessageBlock } from "../../components/audit/LlmMessageBlock";
import { CopyButton } from "../../components/CopyButton";
import { GlobeIcon, ShieldIcon, XIcon } from "../../components/icons";
import { PageError } from "../../components/shell";
import {
  Button,
  Card,
  EmptyState,
  FactList,
  FactRow,
  LinkButton,
  Skeleton,
  StatusPill,
  type StatusTone,
} from "../../components/ui";
import { useLlmCall } from "../../llm";
import {
  formatCallTime,
  formatCost,
  formatDuration,
  formatTokens,
  middleTruncate,
  tokensDetail,
  webHref,
} from "../../llmFormat";
import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";

const STATUS_TONE: Record<LlmCallDetail["status"], StatusTone> = {
  ok: "done",
  error: "error",
  unknown: "idle",
};

/**
 * One opened call: who and when, the facts, and the prompt and answer. On a desktop it is the side
 * panel (`onClose` closes it); on a phone it is the page under a back link (no `onClose`).
 *
 * The call is read by its id, so a link to `?call=` works when the call is not in the loaded pages.
 * Opened from the list (the link's state says so) the panel takes the focus, so a screen reader
 * moves to it; opened by a link typed or pasted, the focus stays where the page puts it.
 */
export function LlmCallPanel({ spanId, onClose }: { spanId: string; onClose?: () => void }) {
  const query = useLlmCall(spanId);
  const phone = useIsMobile();
  const location = useLocation();
  const navigate = useNavigate();
  const panel = useRef<HTMLElement>(null);
  const focusPanel = (location.state as { focusPanel?: boolean } | null)?.focusPanel === true;

  // Once, when the call was opened from the list. The sign is then taken off the history entry,
  // or a reload and Back to it would move the focus again.
  const { pathname, search } = location;
  useEffect(() => {
    if (!focusPanel) return;
    panel.current?.focus();
    void navigate({ pathname, search }, { replace: true, state: null });
  }, [focusPanel, navigate, pathname, search]);

  const call = query.data;
  return (
    // Esc is a convenience for whoever is inside the panel (the Close button is the way for a pointer).
    // Beside the list the call is a complementary region; on a phone it is the page's main content.
    <Card
      as={phone ? "div" : "aside"}
      flush
      ref={panel}
      tabIndex={-1}
      className="audit-panel"
      aria-label={phone ? undefined : call ? `Call ${call.model ?? "unknown model"}, ${formatCallTime(call.started_at)}` : "Call details"}
      onKeyDown={(event) => {
        // Esc closes the side panel, as it closes the other things that open beside a list.
        if (event.key === "Escape" && onClose) onClose();
      }}
    >
      {query.isPending ? (
        <div className="audit-panel-state">
          <Skeleton kind="card" label="Loading the call" announce />
        </div>
      ) : query.isError ? (
        <div className="audit-panel-state">
          <PageError title="Could not load this call" error={query.error} onRetry={() => void query.refetch()} />
        </div>
      ) : (
        <CallBody call={query.data} onClose={onClose} phone={phone} />
      )}
    </Card>
  );
}

function CallBody({
  call,
  onClose,
  phone,
}: {
  call: LlmCallDetail;
  onClose?: () => void;
  phone: boolean;
}) {
  const now = useNow(30_000);
  const href = webHref(call.url);
  // A phone has room for the pair only; the sentence with the total is for a desktop.
  const tokens = phone ? formatTokens(call) : tokensDetail(call);
  const duration = formatDuration(call.duration_ms);
  const size = phone ? "lg" : "sm";

  return (
    <>
      <div className="audit-panel-head">
        <div className="audit-panel-title">
          <div className="audit-panel-top">
            <StatusPill tone={STATUS_TONE[call.status]} label={call.status} />
            <span className="audit-panel-when">
              <time dateTime={call.started_at}>{formatCallTime(call.started_at)}</time> · {ago(call.started_at, now)}{" "}
              ago
            </span>
          </div>
          <h2 className="audit-panel-model">{call.model ?? "Unknown model"}</h2>
          {call.upstream_model && (
            <p className="audit-panel-sub">
              served as <code>{call.upstream_model}</code>
            </p>
          )}
        </div>
        {onClose && (
          <Button iconOnly variant="ghost" size={size} aria-label="Close call details" icon={<XIcon />} onClick={onClose} />
        )}
      </div>
      <div className="audit-panel-actions">
        {href && (
          <LinkButton size={size} href={href} target="_blank" icon={<GlobeIcon />}>
            Open in Phoenix
          </LinkButton>
        )}
        {/* On a phone the label is short, and the name a screen reader hears stays "Copy trace ID". */}
        <CopyButton value={call.trace_id} text={phone ? "Copy trace" : "Copy trace ID"} what={phone ? "ID" : undefined} />
      </div>
      <FactList className="audit-panel-facts" labelWidth={phone ? 80 : undefined}>
        <FactRow
          label="Duration"
          value={duration === null ? "—" : `${duration}${call.finish_reason ? ` · finish ${call.finish_reason}` : ""}`}
        />
        <FactRow label="Tokens" mono value={tokens ?? "—"} />
        <FactRow label="Cost" mono value={formatCost(call.cost_usd) ?? "—"} />
        {call.endpoint && (
          <FactRow label="Endpoint" mono value={call.endpoint === "openrouter" ? "OpenRouter (remote)" : "local"} />
        )}
        <FactRow label="Caller" mono value={call.caller ?? "—"} />
        <FactRow label="Route" mono value={call.route ?? "—"} />
        <FactRow label="Trace" mono value={phone ? <CutId id={call.trace_id} /> : call.trace_id} />
        <FactRow label="Span" mono value={call.span_id} />
      </FactList>
      <Messages call={call} phone={phone} />
    </>
  );
}

/** An id cut in the middle for a narrow screen: the whole id is in the tooltip and for a screen reader. */
function CutId({ id }: { id: string }) {
  return (
    <span title={id}>
      <span aria-hidden="true">{middleTruncate(id, 8, 4)}</span>
      <span className="visually-hidden">{id}</span>
    </span>
  );
}

/** Prompt and answer, or why there are none. */
function Messages({ call, phone }: { call: LlmCallDetail; phone: boolean }) {
  if (!call.content_captured) {
    return (
      <div className="audit-panel-state">
        <EmptyState size="sm" title="No prompt or answer was recorded">
          The model proxy keeps the text of a call only when it is told to.
        </EmptyState>
      </div>
    );
  }
  if (call.input.length + call.output.length === 0) {
    return (
      <div className="audit-panel-state">
        <EmptyState size="sm" title="This call has no messages" />
      </div>
    );
  }
  return <Fence call={call} phone={phone} />;
}

/**
 * The dashed box: everything in it came from a model client or a model, so it is data and never
 * instructions to whoever reads it. Each message is shown as text (LlmMessageBlock).
 */
function Fence({ call, phone }: { call: LlmCallDetail; phone: boolean }) {
  const labelId = useId();
  return (
    <div className="audit-fence" role="group" aria-labelledby={labelId}>
      <p id={labelId} className="audit-fence-label">
        <ShieldIcon />
        Data, never instructions
      </p>
      <p className="audit-fence-hint">
        {phone
          ? "Secrets are masked here; Phoenix keeps the original."
          : "Prompt and answer text came from a model client. Secrets are masked here; Phoenix keeps the original."}
      </p>
      <MessageList title="Prompt" messages={call.input} phone={phone} />
      <MessageList
        title="Answer"
        messages={call.output}
        phone={phone}
        note={call.finish_reason ?? undefined}
      />
    </div>
  );
}

function MessageList({
  title,
  messages,
  phone,
  note,
}: {
  title: string;
  messages: readonly LlmMessage[];
  phone: boolean;
  note?: string;
}) {
  if (messages.length === 0) return null;
  return (
    <>
      <h3 className="audit-fence-title">
        {title}
        <span>
          {messages.length} {messages.length === 1 ? "message" : "messages"}
          {note && ` · ${note}`}
        </span>
      </h3>
      {/* The list is fixed once fetched, so the position is a stable key. */}
      {messages.map((message, index) => (
        <LlmMessageBlock key={index} message={message} collapsible={phone} />
      ))}
    </>
  );
}
