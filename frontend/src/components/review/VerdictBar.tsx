import { useId, useRef, useEffect, useState } from "react";
import type { ReviewEvent, ReviewPage } from "../../api/client";
import { readableText, safeHttpUrl } from "../../reviews";
import { ago } from "../../sessions";
import { SendIcon } from "../sessions/icons";
import { BottomSheet, Button, ChoiceGroup, ChoiceRow, Lamp, LinkButton, SegmentedTabs, TextArea, TextField, type SegmentedItem } from "../ui";
import { ChevronUpIcon, LinkIcon, PullRequestIcon } from "./icons";
import { VERDICTS, type MergeForm, type Moved, type VerdictForm } from "./useVerdict";

const TONES = { COMMENT: "idle", REQUEST_CHANGES: "error", APPROVE: "done" } as const;

const ITEMS: SegmentedItem[] = VERDICTS.map((v) => ({ value: v.value, label: v.label, tone: TONES[v.value] }));

const EVENT_NOTE = { COMMENT: "You commented", REQUEST_CHANGES: "You requested changes", APPROVE: "You approved it" } as const;

/** What changed, as a sentence. */
function movedTitle({ head, base }: Moved): string {
  if (base === null) return "New commits were pushed while you were reading.";
  if (head === null) return "The base branch changed while you were reading.";
  return "New commits were pushed and the base branch changed while you were reading.";
}

/** The author changed the pull request while the operator was reading: what happened, and the way on. */
function MovedNotice({ form }: { form: VerdictForm }) {
  if (form.moved === null) return null;
  const { head, base } = form.moved;
  return (
    <div role="alert" className="rc-bar-moved">
      <p>
        <strong>{movedTitle(form.moved)}</strong> Nothing was sent and your text is kept.{" "}
        {head !== null && (
          <>
            The page now shows <code>{head.slice(0, 7)}</code>.{" "}
          </>
        )}
        {base !== null && (
          <>
            It now goes into <code>{readableText(base)}</code>, so the changes may be different.{" "}
          </>
        )}
        Read what changed first.
      </p>
      <Button type="button" variant="secondary" onClick={form.acceptMove}>
        I have read it
      </Button>
    </div>
  );
}

/**
 * The page's one yellow action. On a desktop a bar pinned to the bottom: the verdict (three
 * choices), a line for the author, what goes with it and Submit review. Submit is `aria-disabled`
 * (not removed) while it cannot go, with the reason in the sentence beside it.
 */
export function VerdictBar({ form, merge }: { form: VerdictForm; merge: MergeForm }) {
  const hintId = useId();
  const blockedId = useId();
  return (
    <form
      className="rc-bar"
      aria-label="Your verdict"
      onSubmit={(event) => {
        event.preventDefault();
        form.submit();
      }}
    >
      <MovedNotice form={form} />
      <SegmentedTabs label="Verdict" items={ITEMS} value={form.event} onChange={(v) => form.setEvent(v as ReviewEvent)} />
      <div className="rc-bar-field">
        <TextField
          label="Review body"
          hideLabel
          placeholder="What the author should know first"
          value={form.body}
          maxLength={10000}
          onChange={form.setBody}
        />
      </div>
      <p id={hintId} className="rc-bar-hint">
        {form.blocked ?? form.summary}
      </p>
      <Button
        type="submit"
        variant="primary"
        icon={<SendIcon />}
        loading={form.pending}
        aria-disabled={form.blocked !== null || undefined}
        aria-describedby={hintId}
      >
        Submit review
      </Button>
      {merge.available && form.moved === null && (
        <Button type="button" variant="primary" icon={<PullRequestIcon />} loading={merge.pending} onClick={merge.merge}>
          Merge
        </Button>
      )}
      {merge.blocked !== null && form.moved === null && (
        <>
          <Button type="button" variant="secondary" icon={<PullRequestIcon />} aria-disabled aria-describedby={blockedId}>
            Merge
          </Button>
          <p id={blockedId} className="rc-bar-error rc-hint">
            {merge.blocked}
          </p>
        </>
      )}
      {(form.error ?? merge.error) && (
        <p role="alert" className="rc-bar-error rc-error">
          {form.error ?? merge.error}
        </p>
      )}
    </form>
  );
}

/**
 * A phone's bar above the tab bar (it slides with it): the verdict chosen, what goes with it, and
 * Submit. Both open the sheet where the verdict is chosen and sent, so nothing goes to GitHub from a
 * stray tap on the bar.
 */
export function PhoneVerdictBar({ form, merge }: { form: VerdictForm; merge: MergeForm }) {
  const [open, setOpen] = useState(false);
  const blockedId = useId();
  const chosen = VERDICTS.find((v) => v.value === form.event) ?? VERDICTS[0];
  return (
    <>
      <div className="rc-bar" role="group" aria-label="Your verdict">
        <button
          type="button"
          className="rc-bar-choice"
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
        >
          <Lamp tone={TONES[form.event]} halo />
          <span>{chosen.label}</span>
          <ChevronUpIcon />
        </button>
        {merge.available && form.moved === null ? (
          <Button variant="primary" size="lg" icon={<PullRequestIcon />} loading={merge.pending} onClick={merge.merge}>
            Merge
          </Button>
        ) : (
          <Button variant="primary" size="lg" icon={<SendIcon />} aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(true)}>
            Submit
          </Button>
        )}
        <p className="rc-bar-hint">{form.moved !== null ? movedTitle(form.moved) : (merge.error ?? form.shortSummary)}</p>
        {merge.blocked !== null && form.moved === null && (
          <div className="rc-bar-blocked">
            <Button size="lg" icon={<PullRequestIcon />} aria-disabled aria-describedby={blockedId}>
              Merge
            </Button>
            <p id={blockedId} className="rc-hint">
              {merge.blocked}
            </p>
          </div>
        )}
      </div>
      <BottomSheet
        open={open}
        onClose={() => setOpen(false)}
        title="Your verdict"
        footer={
          <>
            {form.blocked && <p className="rc-hint">{form.blocked}</p>}
            {form.error && (
              <p role="alert" className="rc-error">
                {form.error}
              </p>
            )}
            <Button
              variant="primary"
              size="lg"
              block
              icon={<SendIcon />}
              loading={form.pending}
              aria-disabled={form.blocked !== null || undefined}
              onClick={() => form.submit(() => setOpen(false))}
            >
              Submit review to GitHub
            </Button>
          </>
        }
      >
        <div className="rc-sheet">
          <MovedNotice form={form} />
          <ChoiceGroup label="Verdict" value={form.event} onChange={(v) => form.setEvent(v as ReviewEvent)}>
            {VERDICTS.map((v) => (
              <ChoiceRow key={v.value} value={v.value} label={v.label} description={v.description} tone={TONES[v.value]} />
            ))}
          </ChoiceGroup>
          <TextArea
            label="Review body"
            rows={4}
            maxLength={10000}
            value={form.body}
            hint="Optional with drafts or findings. Markdown."
            onChange={form.setBody}
          />
          <p className="rc-hint">{form.summary}</p>
        </div>
      </BottomSheet>
    </>
  );
}

/**
 * Where the bar was, for a merged pull request: nothing can be submitted that would change the
 * merge. It takes the focus when it replaces a bar that had it (a submit that found the pull
 * request merged).
 */
export function MergedNote({ page }: { page: ReviewPage }) {
  const note = useRef<HTMLDivElement>(null);
  const href = safeHttpUrl(page.pr.url);
  const last = page.reviews.find((r) => r.state === "submitted");
  const { merged_at } = page.pr;

  // It replaces the bar when a submit finds the pull request merged: the focus was on the bar's button.
  useEffect(() => {
    if (document.activeElement === document.body) note.current?.focus();
  }, []);

  return (
    <div ref={note} className="rc-bar rc-bar-merged" role="group" aria-label="Merged" tabIndex={-1}>
      <Lamp tone="done" halo />
      <p className="rc-bar-hint">
        <strong>{merged_at ? <>Merged <time dateTime={merged_at}>{ago(merged_at)} ago</time>.</> : "Merged."}</strong>{" "}
        {last ? `${EVENT_NOTE[last.event]}; a new review` : "A new review"} would not change the merge.
      </p>
      {href && (
        <LinkButton href={href} target="_blank" variant="ghost" icon={<LinkIcon />}>
          Open on GitHub
        </LinkButton>
      )}
    </div>
  );
}
