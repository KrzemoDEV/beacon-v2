import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, type ReviewFinding, type ReviewPage } from "../../api/client";
import { findingPlace, placeOf, readableText, shortModel, useRefreshReview } from "../../reviews";
import { Button, StatusPill, TextArea } from "../ui";
import { CodeIcon, LinkIcon } from "./icons";
import { BodyText } from "./ReviewText";
import type { ReviewParams } from "./useReviewParams";
import type { VerdictForm } from "./useVerdict";

const TONE = { high: "error", medium: "waiting", low: "idle" } as const;

/**
 * One defect a reviewer reports: how bad, what, where, and the case that fails, with the way to its
 * place and to dismiss it (a high one needs a reason, since it holds an approval back). While the
 * verdict is a request for changes it has a tick: ticked ones go to the author. The words are a
 * model's: text, never markup.
 *
 * Under its line in the diff (`params` left out) the place is the line above it.
 */
export function FindingCard({
  page,
  finding,
  phone,
  level,
  params,
  form,
  onGone,
}: {
  page: ReviewPage;
  finding: ReviewFinding;
  phone: boolean;
  /** The heading level of its title. */
  level: 3 | 4;
  params?: ReviewParams;
  form?: VerdictForm;
  /** It left the place it was in (dismissed), and the focus with it. */
  onGone?: () => void;
}) {
  const pullId = page.pr.pull_id;
  const refresh = useRefreshReview(pullId);
  const [dismissing, setDismissing] = useState(false);
  const [reason, setReason] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const settled = async () => {
    await refresh();
    setDismissing(false);
    setReason("");
    onGone?.();
  };
  const dismiss = useMutation({ mutationFn: () => api.dismissFinding(pullId, finding.finding_id, reason), onSuccess: settled });
  const reopen = useMutation({ mutationFn: () => api.reopenFinding(pullId, finding.finding_id), onSuccess: settled });

  useEffect(() => {
    if (dismissing) field.current?.focus();
  }, [dismissing]);

  const Title = `h${level}` as "h3" | "h4";
  const size = phone ? "lg" : "sm";
  const high = finding.severity === "high";
  const isOpen = finding.state === "open";
  const place = params && findingPlace(page, finding);
  const where = readableText(placeOf(finding));
  const title = readableText(finding.title);
  const by = page.runs.find((r) => r.run_id === finding.run_id);
  const error = dismiss.error ?? reopen.error;

  return (
    <article className="rc-finding" data-severity={finding.severity} data-state={finding.state} aria-label={`${finding.severity} finding: ${title}`}>
      <header className="rc-finding-head">
        <StatusPill size="sm" tone={TONE[finding.severity]} label={finding.severity} />
        <Title className="rc-finding-title">
          <bdi>{title}</bdi>
        </Title>
      </header>
      {params && (
        <p className="rc-finding-place">
          {place && "diff" in place ? (
            <button type="button" className="rc-place-link" onClick={() => params.openInDiff(place.diff.path, place.diff.line)}>
              <CodeIcon />
              <bdi>{where}</bdi>
              <span className="visually-hidden"> in the diff</span>
            </button>
          ) : place ? (
            <a className="rc-place-link" href={place.href} target="_blank" rel="noopener noreferrer">
              <LinkIcon />
              <bdi>{where}</bdi>
              <span className="visually-hidden"> on GitHub</span>
            </a>
          ) : (
            <bdi>{where}</bdi>
          )}
        </p>
      )}
      <div className="rc-body">
        <BodyText text={finding.failure} />
      </div>
      {!isOpen && (
        <p className="rc-hint">
          Dismissed{finding.reason ? <>: <bdi>{finding.reason}</bdi></> : " without a reason."}
        </p>
      )}
      {dismissing ? (
        <form
          className="rc-edit"
          onSubmit={(event) => {
            event.preventDefault();
            if (reason.trim() || !high) dismiss.mutate();
          }}
        >
          <TextArea
            ref={field}
            label={high ? "Why it does not hold, or is accepted" : "Reason (optional)"}
            value={reason}
            onChange={setReason}
            rows={2}
            maxLength={1000}
            required={high}
          />
          <div className="rc-actions">
            <Button
              type="submit"
              variant="secondary"
              size={size}
              loading={dismiss.isPending}
              aria-disabled={(high && !reason.trim()) || undefined}
              aria-label={`Dismiss: ${title}`}
            >
              Dismiss it
            </Button>
            <Button
              variant="ghost"
              size={size}
              onClick={() => {
                setDismissing(false);
                dismiss.reset();
                // The button comes back with the next render.
                requestAnimationFrame(() => opener.current?.focus());
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="rc-actions">
          <span className="rc-hint rc-grow">
            {by && (
              <>
                <span className="visually-hidden">found by </span>
                <span className="rc-mono">{shortModel(by.model)}</span>
              </>
            )}
            {finding.review_id !== null && " · sent to GitHub"}
          </span>
          {isOpen && form?.sends(finding) !== undefined && (
            <label className="rc-send">
              <input
                type="checkbox"
                className="rc-check"
                checked={form.sends(finding)}
                aria-label={`Send to the author: ${title}`}
                onChange={(event) => form.setSends(finding, event.target.checked)}
              />
              Send
            </label>
          )}
          {isOpen ? (
            <Button ref={opener} variant="ghost" size={size} aria-label={`Dismiss ${title}`} onClick={() => setDismissing(true)}>
              Dismiss
            </Button>
          ) : (
            <Button variant="ghost" size={size} loading={reopen.isPending} aria-label={`Reopen ${title}`} onClick={() => reopen.mutate()}>
              Reopen
            </Button>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="rc-error">
          {error.message}
        </p>
      )}
    </article>
  );
}
