import { useId, useMemo, useState, type ReactNode } from "react";
import type { AiStatus } from "../../api/chat";
import type { SpecEdit, SpecOut, SpecSource } from "../../api/tasks";
import { ago } from "../../sessions";
import {
  complexityWord,
  COMPLEXITIES,
  isEditedRefusal,
  isGenerating,
  sourceLabel,
  sourcesLine,
  specPill,
  specRefusal,
  specSentLine,
  specSummary,
  suggestedModel,
} from "../../taskSpecs";
import { complexityTone } from "../../tasks";
import { parseMarkdown } from "../../eventText";
import { specChars } from "../../tldr";
import { useIsMobile } from "../../useIsMobile";
import { Markdown } from "../Markdown";
import {
  AlertIcon,
  ChevronDownIcon,
  PencilIcon,
  RefreshIcon,
  SparkleIcon,
} from "../icons";
import {
  Button,
  Callout,
  IconChip,
  ResponsiveOverlay,
  Select,
  StatusPill,
  Tag,
  cx,
} from "../ui";
import {
  CodeIcon,
  ContextIcon,
  FlaskIcon,
  GaugeIcon,
  HelpIcon,
  LedgerIcon,
  BookIcon,
  StepsIcon,
} from "./icons";
import { SpecEditForm } from "./SpecEditForm";
import { modelOptions, remoteModels } from "../modelOptions";
import { SummaryBlock } from "../tldr/SummaryBlock";

/** What the panel needs to know about the model that writes specs. */
export type SpecAi =
  | (Pick<
      AiStatus,
      "configured" | "reachable" | "spec_models" | "default_model" | "spec_model"
    > &
      Partial<Pick<AiStatus, "model_endpoints">>)
  | undefined;

type Props = {
  /** The task's current spec, else its newest generation; null when it has none. */
  spec: SpecOut | null;
  /** A newer generation than `spec`: a Regenerate queued, running or failed. */
  regeneration?: SpecOut | null;
  ai: SpecAi;
  /** Why a spec cannot be asked for yet (the New task form has no project), or null. */
  blockedReason?: string | null;
  /** The text the spec was written from has changed since (a draft cannot ask the server). */
  stale?: boolean;
  /** Which way the spec reached the session that holds the task, when it does. */
  sent?: "whole" | "pointer" | null;
  /** A request to write a spec is on its way to the server. */
  asking: boolean;
  /** The server's refusal of the last request to write one. */
  askError: unknown;
  onGenerate: (model: string, replaceEdits: boolean) => void;
  /** Saves an edit; rejects with the server's refusal. */
  onSave: (edit: SpecEdit, specId: string) => Promise<unknown>;
  saving: boolean;
  saveError: unknown;
  /** Removes the spec with its earlier generations; absent where that makes no sense. */
  onRemove?: () => Promise<unknown>;
  removing?: boolean;
};

/**
 * The execution spec of a task (or of a task being written): a model's plan from the brief, the
 * criteria and what the project knows. Its states are the generation's: none yet, queued, generating,
 * generated, edited by you, failed. Written on demand (Generate, Regenerate with a model choice),
 * editable in place; a regeneration over your edits asks first. Everything shown is model text over
 * agent-written data: plain text and the panel's own Markdown, never a link.
 *
 * Open on a desktop; on a phone a one-line summary behind a chevron, as drawn.
 */
export function SpecPanel(props: Props) {
  const {
    spec,
    regeneration = null,
    ai,
    blockedReason = null,
    stale = false,
    sent = null,
    asking,
    askError,
  } = props;
  const phone = useIsMobile();
  const titleId = useId();
  const [chosen, setChosen] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<boolean | null>(null);
  // The spec an edit was opened on: a save goes to it even if a newer one becomes current meanwhile.
  const [editing, setEditing] = useState<string | null>(null);

  // Only the models allowed to see specs: an OpenRouter one needs beacon.spec.
  const models = ai?.spec_models ?? [];
  // The model of the spec generator role comes first, then the chat's default.
  const fallback = [ai?.spec_model, ai?.default_model].find(
    (name) => name && models.includes(name),
  );
  const model =
    chosen ??
    (spec && models.includes(spec.model)
      ? spec.model
      : (fallback ?? models[0] ?? ""));
  const unavailable =
    ai === undefined
      ? null
      : !ai.configured
        ? "AI is off, so no spec can be written."
        : !ai.reachable
          ? "The AI endpoint is not answering right now."
          : null;
  const cannot =
    blockedReason ??
    unavailable ??
    (models.length === 0 && ai ? "No model is offered for specs." : null);
  const reasonId = useId();

  const open = spec !== null && spec.status === "done";
  const busy =
    asking ||
    (spec !== null && isGenerating(spec)) ||
    (regeneration !== null && isGenerating(regeneration));
  const showBody = open && (expanded ?? !phone);
  const refusal = askError
    ? (specRefusal(askError) ??
      (askError instanceof Error ? askError.message : "The request failed."))
    : null;
  const wantsReplace = isEditedRefusal(askError);

  const picker = (
    <Select
      label="Model"
      value={model}
      onChange={setChosen}
      options={modelOptions(models, remoteModels(ai?.model_endpoints))}
      block={phone}
    />
  );
  const ask = (replace: boolean) => props.onGenerate(model, replace);

  const generateButton = (label: string) => (
    <Button
      // Never the yellow one: the page or window that holds the panel has its own primary action.
      variant="secondary"
      size={phone ? "lg" : "md"}
      icon={spec === null ? <SparkleIcon /> : <RefreshIcon />}
      loading={asking}
      aria-disabled={cannot !== null || busy ? true : undefined}
      aria-describedby={cannot !== null ? reasonId : undefined}
      onClick={() => ask(false)}
    >
      {label}
    </Button>
  );

  const failedNote = (failed: SpecOut) => (
    <Callout
      tone="error"
      icon={<AlertIcon />}
      title="The spec could not be written"
      alert={false}
    >
      <span className="tk-spec-error">
        {failed.error ?? "The generation failed."}
      </span>
    </Callout>
  );

  // No spec yet: say what it is and offer to write it.
  if (spec === null) {
    return (
      <section className="tk-spec" data-state="none" aria-labelledby={titleId}>
        <header className="tk-spec-head">
          <IconChip tone="chat">
            <SparkleIcon />
          </IconChip>
          <div className="tk-spec-title">
            <h2 id={titleId}>Execution spec</h2>
            <p className="tk-spec-meta">
              A model writes the plan from the brief, the criteria and what the
              project knows. The agent starts from it.
            </p>
          </div>
        </header>
        <div className="tk-spec-actions">
          {models.length > 0 && picker}
          {generateButton("Generate spec")}
        </div>
        {cannot && (
          <p id={reasonId} className="tk-spec-reason">
            {cannot}
          </p>
        )}
        {refusal && (
          <p role="alert" className="tk-error">
            {refusal}
          </p>
        )}
      </section>
    );
  }

  const pill = specPill(spec);
  const written = spec.finished_at ?? spec.created_at;
  const sentLine = showBody || !open ? specSentLine(sent) : null;
  const showActions =
    editing === null &&
    ((open && showBody) ||
      spec.status === "failed" ||
      regeneration?.status === "failed");

  return (
    <section
      className="tk-spec"
      data-state={pill.label}
      data-open={showBody || undefined}
      aria-labelledby={titleId}
    >
      <header className="tk-spec-head">
        <IconChip tone="chat">
          <SparkleIcon />
        </IconChip>
        <div className="tk-spec-title">
          <h2 id={titleId}>
            Execution spec
            <StatusPill tone={pill.tone} label={pill.label} />
          </h2>
          {open && (
            <p className="tk-spec-meta">
              <time dateTime={written}>{ago(written)} ago</time> · {spec.model}{" "}
              · {sourcesLine(spec.sources)}
            </p>
          )}
        </div>
        {showActions && (
          <div className="tk-spec-actions">
            {models.length > 0 && picker}
            {spec.state === "edited" && open ? (
              <ReplaceEdits
                phone={phone}
                onConfirm={() => ask(true)}
                disabled={cannot !== null || busy}
                reasonId={cannot !== null ? reasonId : undefined}
                asking={asking}
              />
            ) : (
              generateButton(
                spec.status === "failed" ? "Generate again" : "Regenerate",
              )
            )}
            {open && (
              <Button
                variant="ghost"
                size={phone ? "lg" : "md"}
                icon={<PencilIcon />}
                aria-disabled={busy || undefined}
                onClick={() => setEditing(spec.spec_id)}
              >
                Edit spec
              </Button>
            )}
            {props.onRemove && (
              <RemoveSpec
                phone={phone}
                onRemove={props.onRemove}
                removing={props.removing ?? false}
              />
            )}
          </div>
        )}
        {open && (
          <Button
            className="tk-spec-toggle"
            variant="ghost"
            iconOnly
            size={phone ? "lg" : "md"}
            aria-label={showBody ? "Collapse the spec" : "Expand the spec"}
            aria-expanded={showBody}
            icon={
              <ChevronDownIcon className={showBody ? "flipped" : undefined} />
            }
            onClick={() => setExpanded(!showBody)}
          />
        )}
      </header>

      {spec.status === "queued" || spec.status === "running" ? (
        <p className="tk-spec-wait" role="status">
          {spec.status === "queued"
            ? "Waiting for the worker to pick it up."
            : "The model is writing it; this takes a minute or two."}{" "}
          It appears here when it is done.
        </p>
      ) : null}
      {spec.status === "failed" && failedNote(spec)}

      {open && !showBody && (
        <p className="tk-spec-summary">{specSummary(spec)}</p>
      )}

      {regeneration && isGenerating(regeneration) && (
        <p className="tk-spec-wait" role="status">
          A new spec is being written (
          {regeneration.status === "queued" ? "queued" : "generating"}). This
          one stays until it is done.
        </p>
      )}
      {regeneration?.status === "failed" && failedNote(regeneration)}
      {open && stale && (
        <p className="tk-spec-stale" data-tone="waiting">
          <AlertIcon />
          <span>
            The brief or the criteria changed since this spec was written.
            Regenerate it to bring it up to date.
          </span>
        </p>
      )}
      {sentLine && <p className="tk-spec-sent">{sentLine}</p>}

      {cannot && (open || spec.status === "failed") && (
        <p id={reasonId} className="tk-spec-reason">
          {cannot}
        </p>
      )}
      {wantsReplace ? (
        <Callout
          tone="waiting"
          icon={<AlertIcon />}
          title="This spec holds your edits"
          alert
          actions={
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              loading={asking}
              onClick={() => ask(true)}
            >
              Replace my edits
            </Button>
          }
        >
          A new spec replaces them once it is written. Until then the one you
          edited stays.
        </Callout>
      ) : (
        refusal && (
          <p role="alert" className="tk-error">
            {refusal}
          </p>
        )
      )}

      {editing !== null && open && (
        <SpecEditForm
          spec={spec}
          saving={props.saving}
          error={
            props.saveError
              ? (specRefusal(props.saveError) ??
                (props.saveError instanceof Error
                  ? props.saveError.message
                  : "The spec was not saved."))
              : null
          }
          key={editing}
          onSave={(edit) =>
            void props.onSave(edit, editing).then(
              () => setEditing(null),
              () => undefined,
            )
          }
          onCancel={() => setEditing(null)}
        />
      )}

      {showBody && editing === null && (
        <>
          <SummaryBlock
            kind="spec"
            source={spec.spec_id}
            chars={specChars(spec)}
            place="inset"
            level={3}
            title="Summary of the spec"
            action="Summarize spec"
          />
          <SpecBody spec={spec} />
        </>
      )}
    </section>
  );
}

/** Regenerate over edits: a confirmation first, in a popover (a sheet on a phone), with the destructive button. */
function ReplaceEdits({
  phone,
  onConfirm,
  disabled,
  reasonId,
  asking,
}: {
  phone: boolean;
  onConfirm: () => void;
  disabled: boolean;
  reasonId: string | undefined;
  asking: boolean;
}) {
  return (
    <ResponsiveOverlay
      title="Replace your edits?"
      width={360}
      trigger={(props) => (
        <Button
          {...props}
          size={phone ? "lg" : "md"}
          icon={<RefreshIcon />}
          loading={asking}
          aria-disabled={disabled || undefined}
          aria-describedby={reasonId}
          onClick={(event) => {
            if (!disabled) props.onClick(event);
          }}
        >
          Regenerate
        </Button>
      )}
    >
      {({ close }) => (
        <div className="tk-confirm">
          <p>
            This spec holds your edits. A new one is written from the brief and
            the criteria and replaces them when it is done; the spec you edited
            stays until then.
          </p>
          <div className="tk-confirm-actions">
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              onClick={() => {
                close();
                onConfirm();
              }}
            >
              Replace my edits
            </Button>
            <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}

/** Remove the spec and its earlier generations: confirmed in a popover or sheet. */
function RemoveSpec({
  phone,
  onRemove,
  removing,
}: {
  phone: boolean;
  onRemove: () => Promise<unknown>;
  removing: boolean;
}) {
  const [failure, setFailure] = useState<string | null>(null);
  return (
    <ResponsiveOverlay
      title="Remove the spec?"
      width={360}
      onOpenChange={(open) => {
        if (!open) setFailure(null);
      }}
      trigger={(props) => (
        <Button {...props} variant="ghost" size={phone ? "lg" : "md"}>
          Remove spec…
        </Button>
      )}
    >
      {({ close }) => (
        <div className="tk-confirm">
          <p>
            The spec and its earlier versions are deleted. The task stays; you
            can write a new spec any time.
          </p>
          {failure && (
            <p role="alert" className="tk-error">
              {failure}
            </p>
          )}
          <div className="tk-confirm-actions">
            <Button
              variant="destructive"
              size={phone ? "lg" : "md"}
              loading={removing}
              onClick={() =>
                void onRemove().then(
                  () => close(),
                  (error: unknown) =>
                    setFailure(
                      error instanceof Error
                        ? error.message
                        : "The spec was not removed.",
                    ),
                )
              }
            >
              Remove spec
            </Button>
            <Button variant="ghost" size={phone ? "lg" : "md"} onClick={close}>
              Keep it
            </Button>
          </div>
        </div>
      )}
    </ResponsiveOverlay>
  );
}

/** The spec's content: complexity, approach, tests on one side; risks, context used and open questions on the other. */
function SpecBody({ spec }: { spec: SpecOut }) {
  const tier = suggestedModel(spec);
  return (
    <div className="tk-spec-body">
      <div className="tk-spec-col">
        {spec.complexity && (
          <div className="tk-complexity">
            <div className="tk-complexity-head">
              <span className="tk-kicker">
                <GaugeIcon /> Complexity
              </span>
              <b data-tone={complexityTone(spec.complexity)}>
                {spec.complexity} · {complexityWord(spec.complexity)}
              </b>
            </div>
            <span
              className="tk-complexity-bar"
              aria-hidden="true"
              data-tone={complexityTone(spec.complexity)}
              data-level={COMPLEXITIES.indexOf(spec.complexity) + 1}
            >
              <i />
              <i />
              <i />
              <i />
            </span>
            {spec.complexity_reason && (
              <p className="tk-complexity-reason">{spec.complexity_reason}</p>
            )}
            {tier && (
              <p className="tk-complexity-tier">
                <SparkleIcon /> Suggested model <code>{tier}</code>
              </p>
            )}
          </div>
        )}
        <SpecList
          icon={<StepsIcon />}
          tone="tasks"
          title="Approach"
          items={spec.approach}
          ordered
          unit="step"
        />
        <SpecList
          icon={<FlaskIcon />}
          tone="done"
          title="Areas to cover with tests"
          items={spec.tests}
        />
      </div>
      <div className="tk-spec-col">
        <SpecList
          icon={<AlertIcon />}
          tone="waiting"
          title="Risks"
          items={spec.risks}
        />
        <SpecSources sources={spec.sources} />
        <SpecList
          icon={<HelpIcon />}
          tone="working"
          title="Open questions"
          items={spec.open_questions}
        />
      </div>
    </div>
  );
}

function SpecSection({
  icon,
  tone,
  title,
  count,
  children,
}: {
  icon: ReactNode;
  tone: "tasks" | "done" | "waiting" | "working" | "projects";
  title: string;
  count: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className="tk-spec-section" aria-labelledby={id}>
      <div className="tk-spec-section-head">
        <IconChip tone={tone} size="sm">
          {icon}
        </IconChip>
        <h3 id={id}>{title}</h3>
        <span className="tk-spec-count">{count}</span>
      </div>
      {children}
    </section>
  );
}

function SpecList({
  icon,
  tone,
  title,
  items,
  ordered = false,
  unit = "",
}: {
  icon: ReactNode;
  tone: "tasks" | "done" | "waiting" | "working";
  title: string;
  items: readonly string[];
  ordered?: boolean;
  unit?: string;
}) {
  if (items.length === 0) return null;
  const List = ordered ? "ol" : "ul";
  return (
    <SpecSection
      icon={icon}
      tone={tone}
      title={title}
      count={
        unit
          ? `${items.length} ${unit}${items.length === 1 ? "" : "s"}`
          : String(items.length)
      }
    >
      <List className="tk-spec-list">
        {items.map((item, i) => (
          <li key={i}>
            <SpecText text={item} />
          </li>
        ))}
      </List>
    </SpecSection>
  );
}

/** One entry of a list: model text, read by the panel's own parser (code and bold, never a link). */
function SpecText({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  return <Markdown blocks={blocks} />;
}

const SOURCE_ICON: Record<SpecSource["kind"], ReactNode> = {
  brief: <ContextIcon />,
  criteria: <ContextIcon />,
  ledger: <LedgerIcon />,
  kb: <BookIcon />,
  code: <CodeIcon />,
};

function SpecSources({ sources }: { sources: readonly SpecSource[] }) {
  if (sources.length === 0) return null;
  return (
    <SpecSection
      icon={<ContextIcon />}
      tone="projects"
      title="Context used"
      count={`${sources.length} source${sources.length === 1 ? "" : "s"}`}
    >
      <ul className={cx("tk-spec-sources")}>
        {sources.map((source, i) => (
          <li key={`${source.kind}-${source.ref}-${i}`}>
            <Tag
              icon={SOURCE_ICON[source.kind]}
              tone={
                source.kind === "ledger" || source.kind === "kb"
                  ? "projects"
                  : "neutral"
              }
              title={sourceLabel(source)}
            >
              {sourceLabel(source)}
            </Tag>
          </li>
        ))}
      </ul>
    </SpecSection>
  );
}
