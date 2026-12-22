import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "../../api/client";
import { kbApi, type AdrDraftContent, type AdrOption, type AdrRequest } from "../../api/kb";
import { useAiStatus } from "../../chat";
import { useAdrDraft, useRefreshKb } from "../../kb";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon, RefreshIcon } from "../icons";
import { kbRefusal } from "../knowledge/useKbActions";
import { modelOptions, remoteModels } from "../modelOptions";
import { Button, Callout, Select, Skeleton, Switch, TextArea, TextField } from "../ui";

/** What a refused draft action tells the operator, by the server's code; anything else is the KB's own wording. */
export function adrRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.code) {
      case "ai_off":
        return "AI is off, so no draft can be written. Publish from the template still works.";
      case "adr_generating":
        return "A model is writing this draft right now; wait for it to finish.";
      case "adr_edited":
        return "This draft holds your edits. Regenerating replaces them.";
      case "adr_not_draftable":
      case "adr_not_editable":
      case "adr_not_publishable":
        return "This request moved on in the meantime; the list shows where it stands now.";
      case "unknown_model":
        return "That model is not offered for ADRs any more. Pick another.";
      case "adr_rate_limited":
        return "Too many drafts this hour. Try again later.";
    }
  }
  return kbRefusal(error);
}

/** One entry per line, kept as typed while editing (a new line starts empty). */
function lines(text: string): string[] {
  return text.split("\n");
}

/** The entries as saved: trimmed, empty ones dropped. */
function clean(entries: string[]): string[] {
  return entries.map((entry) => entry.trim()).filter(Boolean);
}

/** The edited draft as the server takes it: every list without its blank lines. */
function cleaned(content: AdrDraftContent): AdrDraftContent {
  return {
    ...content,
    options: content.options.map((option) => ({ ...option, pros: clean(option.pros), cons: clean(option.cons) })),
    consequences: { positive: clean(content.consequences.positive), negative: clean(content.consequences.negative) },
    open_questions: clean(content.open_questions),
  };
}

/** The optional "PR number or base...head" field as the generate body wants it; null when it is neither. */
export function parseSource(text: string): { pull?: number; compare?: string } | null {
  const value = text.trim();
  if (value === "") return {};
  if (/^#?\d+$/.test(value)) {
    const pull = Number(value.replace("#", ""));
    return pull >= 1 ? { pull } : null;
  }
  return /^[^.\s]+\.\.\.[^.\s]+$/.test(value) ? { compare: value } : null;
}

/**
 * The draft of one ADR request: Generate (or Regenerate) with a model and an optional PR or
 * compare range, the draft's fields to edit and Save, its sources, and Publish (the draft) or
 * Publish from template. Everything here is model text the operator reviews before it is published.
 */
export function AdrDraftEditor({ request }: { request: AdrRequest }) {
  const phone = useIsMobile();
  const size = phone ? "lg" : "sm";
  const draft = useAdrDraft(request.id);
  const ai = useAiStatus().data;
  const refresh = useRefreshKb();

  const [chosen, setChosen] = useState<string | null>(null);
  const [source, setSource] = useState("");
  // The edited content, from the draft it was opened on; null: nothing edited yet.
  const [edit, setEdit] = useState<{ draftId: number; content: AdrDraftContent } | null>(null);

  const generate = useMutation({
    mutationFn: (replace: boolean) =>
      kbApi.generateAdr(request.id, { model, ...(parseSource(source) ?? {}), replace_edits: replace }),
    onSuccess: refresh,
  });
  const save = useMutation({
    mutationFn: (content: AdrDraftContent) => kbApi.saveAdrDraft(request.id, content),
    onSuccess: () => {
      setEdit(null);
      return refresh();
    },
  });
  const publish = useMutation({
    mutationFn: (fromTemplate: boolean) => kbApi.publishAdr(request.id, fromTemplate),
    onSuccess: refresh,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void refresh();
    },
  });

  const models = ai?.adr_models ?? [];
  const fallback = [ai?.adr_model, ai?.default_model].find((name) => name && models.includes(name));
  const model = chosen ?? fallback ?? models[0] ?? "";
  const sourceBad = parseSource(source) === null;

  if (draft.isPending) return <Skeleton kind="card" label="Loading the draft" />;
  if (draft.error)
    return (
      <Callout tone="error" icon={<AlertIcon />} title="Could not load the draft" alert={false}>
        {adrRefusal(draft.error)}
      </Callout>
    );

  const view = draft.data;
  const state = view.request.state;
  const current = view.current;
  const latest = view.latest;
  const generating = state === "generating" || latest?.status === "generating";
  const content = edit && current && edit.draftId === current.id ? edit.content : (current?.content ?? null);
  const change = (next: Partial<AdrDraftContent>) => {
    if (current && content) setEdit({ draftId: current.id, content: { ...content, ...next } });
  };
  const changeOption = (index: number, next: Partial<AdrOption>) =>
    content && change({ options: content.options.map((option, i) => (i === index ? { ...option, ...next } : option)) });
  const wantsReplace = generate.error instanceof ApiError && generate.error.code === "adr_edited";
  const cannot =
    ai && !ai.configured ? "AI is off, so no draft can be written." : ai && models.length === 0 ? "No model is offered for ADRs." : null;

  return (
    <div className="tk-spec" aria-label={`Draft for ${request.subject}`}>
      {view.stale && (
        <Callout tone="waiting" icon={<AlertIcon />} title="The draft may be out of date" alert={false}>
          The pull request moved on since this draft was written. Regenerate to read the newer changes.
        </Callout>
      )}
      {latest?.status === "failed" && (
        <Callout tone="error" icon={<AlertIcon />} title="The draft could not be written" alert={false}>
          <span className="tk-spec-error">{latest.error ?? "The generation failed."}</span>
        </Callout>
      )}
      {generating && <p role="status">A model is writing the draft; this takes a minute or two.</p>}

      {(state === "awaiting_draft" || state === "drafted") && (
        <div className="rq-toolbar">
          {models.length > 0 && (
            <Select
              label="Model"
              value={model}
              onChange={setChosen}
              options={modelOptions(models, remoteModels(ai?.model_endpoints))}
              block={phone}
            />
          )}
          <TextField
            label="PR number or base...head"
            value={source}
            onChange={setSource}
            hint="Optional: where the change is, when Beacon cannot find it."
            error={sourceBad ? "A PR number (42) or a range (main...feature)." : undefined}
          />
          <Button
            size={size}
            icon={<RefreshIcon />}
            loading={generate.isPending}
            aria-disabled={cannot !== null || sourceBad || generating || undefined}
            onClick={() => {
              if (cannot === null && !sourceBad && !generating) generate.mutate(false);
            }}
          >
            {current ? "Regenerate" : "Generate"}
          </Button>
          {cannot && <p>{cannot}</p>}
        </div>
      )}
      {generate.error && (
        <Callout
          tone={wantsReplace ? "waiting" : "error"}
          icon={<AlertIcon />}
          title={wantsReplace ? "Replace your edits?" : "The draft was not started"}
          alert={false}
          actions={
            wantsReplace ? (
              <div className="tk-confirm-actions">
                <Button variant="destructive" size={size} onClick={() => generate.mutate(true)}>
                  Replace my edits
                </Button>
                <Button variant="ghost" size={size} onClick={() => generate.reset()}>
                  Cancel
                </Button>
              </div>
            ) : undefined
          }
        >
          {adrRefusal(generate.error)}
        </Callout>
      )}

      {current && content && (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate(cleaned(content));
          }}
        >
          <p className="tk-spec-meta">
            {current.model}
            {current.edited && " · edited"}
            {current.pull_number !== null && current.repo && ` · ${current.repo}#${current.pull_number}`}
          </p>
          <TextField label="Title" value={content.title} onChange={(title) => change({ title })} />
          <TextArea label="Context" rows={5} value={content.context} onChange={(context) => change({ context })} />
          <fieldset>
            <legend>Options</legend>
            {content.options.map((option, index) => (
              <fieldset key={index}>
                <TextField
                  label={`Option ${index + 1}`}
                  value={option.name}
                  onChange={(name) => changeOption(index, { name })}
                />
                <TextArea
                  label={`Pros of option ${index + 1}`}
                  hint="One per line."
                  value={option.pros.join("\n")}
                  onChange={(text) => changeOption(index, { pros: lines(text) })}
                />
                <TextArea
                  label={`Cons of option ${index + 1}`}
                  hint="One per line."
                  value={option.cons.join("\n")}
                  onChange={(text) => changeOption(index, { cons: lines(text) })}
                />
                <Switch checked={option.chosen} onChange={(chosenNow) => changeOption(index, { chosen: chosenNow })}>
                  Chosen
                </Switch>
              </fieldset>
            ))}
          </fieldset>
          <TextArea label="Decision" rows={4} value={content.decision} onChange={(decision) => change({ decision })} />
          <TextArea
            label="Positive consequences"
            hint="One per line."
            value={content.consequences.positive.join("\n")}
            onChange={(text) => change({ consequences: { ...content.consequences, positive: lines(text) } })}
          />
          <TextArea
            label="Negative consequences"
            hint="One per line."
            value={content.consequences.negative.join("\n")}
            onChange={(text) => change({ consequences: { ...content.consequences, negative: lines(text) } })}
          />
          <TextArea
            label="Open questions"
            hint="One per line."
            value={content.open_questions.join("\n")}
            onChange={(text) => change({ open_questions: lines(text) })}
          />
          {current.sources.length > 0 && (
            <>
              <h4>Sources</h4>
              <ul className="pk-list" aria-label="Sources">
                {current.sources.map((s) => (
                  <li key={`${s.kind}:${s.ref}`}>
                    {s.kind} · {s.ref} · {s.title}
                  </li>
                ))}
              </ul>
            </>
          )}
          {save.error && (
            <Callout tone="error" icon={<AlertIcon />} title="Not saved" alert={false}>
              {adrRefusal(save.error)}
            </Callout>
          )}
          <div className="tk-confirm-actions">
            <Button
              type="submit"
              size={size}
              loading={save.isPending}
              aria-disabled={edit === null || state !== "drafted" || undefined}
              onClick={(event) => {
                if (edit === null || state !== "drafted") event.preventDefault();
              }}
            >
              Save
            </Button>
          </div>
        </form>
      )}

      {(state === "awaiting_draft" || state === "drafted") && (
        <div className="tk-confirm-actions">
          {state === "drafted" && (
            <Button
              variant="primary"
              size={size}
              loading={publish.isPending && publish.variables === false}
              aria-disabled={edit !== null || undefined}
              title={edit !== null ? "Save your edits first" : undefined}
              onClick={() => {
                if (edit === null) publish.mutate(false);
              }}
            >
              Publish
            </Button>
          )}
          <Button
            variant="ghost"
            size={size}
            loading={publish.isPending && publish.variables === true}
            onClick={() => publish.mutate(true)}
          >
            Publish from template
          </Button>
        </div>
      )}
      {publish.error && (
        <Callout tone="error" icon={<AlertIcon />} title="Not published" alert={false}>
          {adrRefusal(publish.error)}
        </Callout>
      )}
    </div>
  );
}
