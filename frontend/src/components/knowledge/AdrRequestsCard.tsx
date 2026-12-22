import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import type { AdrRequest } from "../../api/kb";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { RefreshIcon, FileIcon } from "../icons";
import { Button, LinkButton, StatusPill } from "../ui";
import { ExternalIcon } from "../settings/icons";
import { safeKbHref } from "./kbWrites";
import { Section } from "./Section";
import { DocRow } from "./DocRow";
import { GavelIcon } from "./icons";
import { kbRefusal, useRetryAdr } from "./useKbActions";

const PILL = {
  created: { tone: "done", label: "written" },
  failed: { tone: "error", label: "failed" },
  pending: { tone: "idle", label: "pending" },
  awaiting_draft: { tone: "review", label: "awaiting draft" },
  generating: { tone: "working", label: "generating" },
  drafted: { tone: "review", label: "drafted" },
} as const;

/** The state's pill; an unknown state shows its own word. */
export function adrPill(state: string): { tone: "done" | "error" | "idle" | "review" | "working"; label: string } {
  return PILL[state as keyof typeof PILL] ?? { tone: "idle", label: state };
}

function attempts(count: number): string {
  return `${count} ${count === 1 ? "attempt" : "attempts"}`;
}

/** The second line of a request: why it failed, or how it went. */
function detail(request: AdrRequest, now: number): string {
  if (request.state === "failed") return request.error ?? "The request failed.";
  const parts = [attempts(request.attempts)];
  if (request.state === "created" && request.done_at) parts.push(`done ${ago(request.done_at, now)} ago`);
  if (request.state === "pending") parts.push("waiting for the worker");
  if (request.state === "awaiting_draft") parts.push("waiting for you to generate or publish it on the Review page");
  if (request.state === "generating") parts.push("a model is writing the draft");
  if (request.state === "drafted") parts.push("draft ready for your review");
  if (request.generator) parts.push(request.generator === "model" ? "written by a model" : "from the template");
  return parts.join(" · ");
}

/**
 * The accepted decisions Beacon turns into ADR pages in the KB: written (with a link to the page in
 * the KB's viewer when there is one), waiting, or failed with the reason and Retry. Retry is a quiet
 * button: nothing here is the page's one recommended action.
 */
export function AdrRequestsCard({
  requests,
  browseUrl,
  now = Date.now(),
}: {
  requests: AdrRequest[];
  browseUrl: string | null;
  now?: number;
}) {
  const phone = useIsMobile();
  if (requests.length === 0) return null;
  const failed = requests.filter((request) => request.state === "failed").length;
  return (
    <Section
      icon={<GavelIcon />}
      title="ADR requests"
      caption={phone ? (failed > 0 ? `${failed} failed` : `${requests.length} requests`) : "Accepted ledger decisions Beacon turns into ADRs"}
    >
      <ul className="pk-list">
        {requests.map((request) => (
          <RequestRow key={request.id} request={request} browseUrl={browseUrl} stack={phone} now={now} />
        ))}
      </ul>
    </Section>
  );
}

/** One request; it owns its Retry, so a refusal stays on the request it belongs to. */
function RequestRow({ request, browseUrl, stack, now }: { request: AdrRequest; browseUrl: string | null; stack: boolean; now: number }) {
  const retry = useRetryAdr();
  const row = useRef<HTMLLIElement>(null);
  // Retry's button is gone once the request is pending: the focus goes to its row.
  const [focusRow, setFocusRow] = useState(false);
  useEffect(() => {
    if (!focusRow) return;
    row.current?.focus();
    setFocusRow(false);
  }, [focusRow]);

  const pill = adrPill(request.state);
  const failedNow = request.state === "failed";
  const number = request.adr_number === null ? null : `ADR-${String(request.adr_number).padStart(3, "0")}`;
  const href = request.kb_ref ? safeKbHref(browseUrl, request.kb_ref) : null;
  const size = stack ? "lg" : "sm";
  let end: ReactNode = null;
  if (failedNow) {
    end = (
      <Button
        size={size}
        icon={<RefreshIcon />}
        loading={retry.isPending}
        aria-label={`Retry ADR for ${request.subject}`}
        onClick={() => retry.mutate(request.id, { onSuccess: () => setFocusRow(true) })}
      >
        Retry
      </Button>
    );
  } else if (href) {
    end = (
      <LinkButton
        href={href}
        variant="ghost"
        size={size}
        icon={<ExternalIcon />}
        aria-label={`Open ${number ?? request.subject} in the KB viewer`}
      >
        Open
      </LinkButton>
    );
  }
  return (
    <DocRow
      ref={row}
      label={`ADR request for ${request.subject}, ${pill.label}`}
      icon={<FileIcon />}
      stack={stack}
      title={
        <>
          {request.subject} · #{request.ledger_seq}
          {request.state === "created" && number && <> → {number}</>}
          {failedNow && ` · ${attempts(request.attempts)}`}
        </>
      }
      detail={detail(request, now)}
      error={retry.error ? kbRefusal(retry.error) : null}
      status={<StatusPill size="sm" tone={pill.tone} label={pill.label} />}
      end={end}
    />
  );
}
