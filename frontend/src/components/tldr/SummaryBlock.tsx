import { useEffect, useId, useRef } from "react";
import type { Tldr, TldrKind, TldrText } from "../../api/tldrs";
import { useAiStatus } from "../../chat";
import { shortModel } from "../../reviews";
import { ago } from "../../sessions";
import {
  MIN_SOURCE_CHARS,
  isWriting,
  setTldrLanguage,
  tldrRefusal,
  useTldr,
  useTldrLanguage,
  type TldrLanguage,
} from "../../tldr";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon, ChevronDownIcon, RefreshIcon, SparkleIcon } from "../icons";
import { InlineText } from "../review/ReviewText";
import { Button, IconChip, SegmentedTabs, StatusPill } from "../ui";
import { useKeepFocusWhenRemoved } from "../useKeepFocus";

/** The labels follow the language of the text; the panel's own words stay English. */
const LABELS: Record<TldrLanguage, { next: string; bottom: string; watch: string }> = {
  pl: { next: "Dalej", bottom: "W skrócie", watch: "Uwaga" },
  en: { next: "Next", bottom: "Bottom line", watch: "Watch out" },
};

const LANGUAGES = [
  { value: "pl", label: "PL", spoken: "PL, Polski" },
  { value: "en", label: "EN", spoken: "EN, English" },
];

type Props = {
  /** Which text: its kind and its id, as `POST /api/tldrs` takes them. */
  kind: TldrKind;
  source: string;
  /** How long the text is, in characters. */
  chars: number;
  /** `page`: a card of its own; `card`: inside an entry or an answer; `inset`: inside a tinted panel. */
  place: "page" | "card" | "inset";
  /** The level of its heading. */
  level: 2 | 3 | 4;
  title?: string;
  /** The button's words. */
  action?: string;
  /** The button's name where a page has many of them. It starts with `action`. */
  actionName?: string;
  /** Beside the closed button: what the summary covers. */
  hint?: string;
  /** Under "the text changed": what Summarize again reads. */
  staleHint?: string;
};

/**
 * A model's short version of a long text of this page, in Polish and English, asked for with a click:
 * what to do next, the point, at most five facts, what to watch out for. It is above the text and never
 * replaces it, says which model wrote it, and holds no link and no action on the text: the text may
 * be anyone's. Nothing is drawn when AI is off or the text is short.
 */
export function SummaryBlock(props: Props) {
  const ai = useAiStatus().data;
  if (props.chars < MIN_SOURCE_CHARS || !ai?.configured) return null;
  // Another text (the spec was written again) starts closed.
  return <Block key={`${props.kind}:${props.source}`} {...props} />;
}

function Block({ kind, source, place, level, title = "Summary", action = "Summarize", actionName, hint, staleHint }: Props) {
  const phone = useIsMobile();
  const titleId = useId();
  const language = useTldrLanguage();
  const { open, tldr, asking, error, show, hide, ask } = useTldr(kind, source);
  const size = phone ? "lg" : "sm";

  // Summarize goes with the click, and so does Hide: the focus moves to the block's title, and back.
  const button = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const clicked = useRef(false);
  useEffect(() => {
    if (clicked.current) (open ? heading : button).current?.focus();
    clicked.current = false;
  }, [open]);

  if (!open) {
    return (
      <div className="tldr-closed" data-place={place}>
        <Button
          ref={button}
          variant="ghost"
          size={size}
          icon={<SparkleIcon />}
          aria-label={actionName}
          onClick={() => {
            clicked.current = true;
            show();
          }}
        >
          {action}
        </Button>
        {hint && <span className="tldr-hint">{hint}</span>}
      </div>
    );
  }

  const content = tldr?.content ?? null;
  const failure = error ? tldrRefusal(error) : tldr?.status === "failed" ? `No summary was written: ${tldr.error ?? "the model failed"}` : null;
  const writing = failure === null && content === null;
  const stale = content !== null && tldr?.stale === true;
  const notice = failure ?? (stale ? ["The text changed after this summary was written.", staleHint].filter(Boolean).join(" ") : null);
  const Heading = `h${level}` as const;

  return (
    <section className="tldr" data-place={place} data-focus-home tabIndex={-1} aria-labelledby={titleId} aria-busy={writing || undefined}>
      <header className="tldr-head">
        {place === "page" ? (
          <IconChip tone="chat">
            <SparkleIcon />
          </IconChip>
        ) : (
          <span className="tldr-icon">
            <SparkleIcon />
          </span>
        )}
        <Heading ref={heading} id={titleId} tabIndex={-1}>
          {title}
        </Heading>
        {content && (
          <SegmentedTabs
            label="Summary language"
            items={LANGUAGES}
            value={language}
            onChange={(value) => setTldrLanguage(value === "pl" ? "pl" : "en")}
          />
        )}
        <Button
          variant="ghost"
          size={size}
          icon={<ChevronDownIcon className="tldr-up" />}
          onClick={() => {
            clicked.current = true;
            hide();
          }}
          {...(phone ? { iconOnly: true, "aria-label": "Hide the summary" } : { children: "Hide", "aria-label": "Hide the summary" })}
        />
        <Meta tldr={tldr} failed={failure !== null && content === null} />
      </header>
      <p role="status" className="visually-hidden">
        {writing ? "The summary is being written." : content ? "The summary is ready." : ""}
      </p>

      {notice && (
        <Notice text={notice} failed={failure !== null} asking={asking} onAsk={ask} />
      )}
      {writing && (
        <div className="tldr-wait" aria-hidden="true">
          <i />
          <i />
          <i />
        </div>
      )}
      {content && <Words text={content[language]} language={language} />}
      {content && content.omitted > 0 && (
        <p className="tldr-omitted">
          {content.omitted === 1
            ? "1 finding did not fit the model's input, so this summary leaves it out. All of them are listed above."
            : `${content.omitted} findings did not fit the model's input, so this summary leaves them out. All of them are listed above.`}
        </p>
      )}
    </section>
  );
}

/** Why there is no summary, or that it is out of date, with the button that asks again. */
function Notice({ text, failed, asking, onAsk }: { text: string; failed: boolean; asking: boolean; onAsk: () => void }) {
  const phone = useIsMobile();
  const button = useRef<HTMLButtonElement>(null);
  useKeepFocusWhenRemoved(button);
  return (
    <div className="tldr-notice">
      <span role={failed ? "alert" : undefined}>{text}</span>
      <Button ref={button} size={phone ? "lg" : "sm"} block={phone} icon={failed ? <RefreshIcon /> : <SparkleIcon />} loading={asking} onClick={onAsk}>
        {failed ? "Try again" : "Summarize again"}
      </Button>
    </div>
  );
}

/** Where it stands, and who writes (or wrote) it, when. */
function Meta({ tldr, failed }: { tldr: Tldr | null; failed: boolean }) {
  const model = tldr && <code>{shortModel(tldr.model)}</code>;
  const at = tldr && (tldr.finished_at ?? tldr.created_at);
  const when = at && (
    <time dateTime={at} title={new Date(at).toLocaleString()}>
      {ago(at)} ago
    </time>
  );
  if (failed) {
    return (
      <p className="tldr-meta">
        <StatusPill tone="error" label="failed" size="sm" />
        {model && <>Model {model}</>} {when}
      </p>
    );
  }
  if (!tldr || tldr.status === "queued") {
    return (
      <p className="tldr-meta">
        <StatusPill tone="idle" label="queued" size="sm" /> Waits for a free worker
      </p>
    );
  }
  return (
    <p className="tldr-meta">
      {isWriting(tldr) && <StatusPill tone="working" label="writing" size="sm" />}
      {tldr.stale && !isWriting(tldr) && <StatusPill tone="stale" label="outdated" size="sm" />}
      By a model {model} {!isWriting(tldr) && when}
    </p>
  );
}

/** The summary in one language, in the order it is read. A line it does not have leaves no gap. */
function Words({ text, language }: { text: TldrText; language: TldrLanguage }) {
  const labels = LABELS[language];
  return (
    <dl className="tldr-words" lang={language}>
      {text.next_step && (
        <div className="tldr-next">
          <dt>{labels.next}</dt>
          <dd>
            <InlineText text={text.next_step} />
          </dd>
        </div>
      )}
      <div className="tldr-bottom">
        <dt>{labels.bottom}</dt>
        <dd>
          <p>
            <InlineText text={text.bottom_line} />
          </p>
          {text.points.length > 0 && (
            <ul>
              {text.points.map((point, i) => (
                <li key={i}>
                  <InlineText text={point} />
                </li>
              ))}
            </ul>
          )}
        </dd>
      </div>
      {text.watch_out && (
        <div className="tldr-watch">
          <dt>
            <AlertIcon />
            {labels.watch}
          </dt>
          <dd>
            <InlineText text={text.watch_out} />
          </dd>
        </div>
      )}
    </dl>
  );
}
