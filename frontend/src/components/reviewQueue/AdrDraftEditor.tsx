import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError } from "../../api/client";
import { kbApi, type AdrDraftContent, type AdrRequest } from "../../api/kb";
import { useAiStatus } from "../../chat";
import { useAdrDraft, useRefreshKb } from "../../kb";
import { adrChars } from "../../tldr";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon, RefreshIcon } from "../icons";
import { kbRefusal } from "../knowledge/useKbActions";
import { modelOptions, remoteModels } from "../modelOptions";
import { SummaryBlock } from "../tldr/SummaryBlock";
import { Button, Callout, MarkdownEditor, Select, Skeleton, TextField } from "../ui";
import { fromMarkdown, toMarkdown } from "./adrMarkdown";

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
 * compare range, the draft as one Markdown text to edit (with its preview, `adrMarkdown.ts` says
 * the layout) and Save, its sources, and Publish (the draft) or Publish from template. Everything
 * here is model text the operator reviews before it is published.
 */
export function AdrDraftEditor({ request }: { request: AdrRequest }) {
  const phone = useIsMobile();
  const size = phone ? "lg" : "sm";
  const draft = useAdrDraft(request.id);
  const ai = useAiStatus().data;
  const refresh = useRefreshKb();

  const [chosen, setChosen] = useState<string | null>(null);
  const [source, setSource] = useState("");
  // The edited Markdown, from the draft it was opened on; null: nothing edited yet.
  const [edit, setEdit] = useState<{ draftId: number; text: string } | null>(null);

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
  const edited = edit && current && edit.draftId === current.id ? edit.text : null;
  const text = edited ?? (current?.content ? toMarkdown(current.content) : null);
  // Only an edit is read back: the stored draft is valid as it is.
  const parsed = edited === null ? null : fromMarkdown(edited);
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
        <div className="rq-adr-gen">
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
            hideLabel
            placeholder="PR number or base...head"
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

      {current?.content && (
        <SummaryBlock
          kind="adr_draft"
          source={String(current.id)}
          chars={adrChars(current.content)}
          place="inset"
          level={4}
          title="Summary of the draft"
          action="Summarize draft"
          hint={edited !== null ? "Reads the saved draft, not your unsaved edits." : undefined}
          staleHint={edited !== null ? "Summarize again reads the saved draft, not your unsaved edits." : undefined}
        />
      )}
      {current?.content && text !== null && (
        <form
          className="rq-adr-form"
          onSubmit={(event) => {
            event.preventDefault();
            if (parsed?.ok && current.content) {
              const { cited_seqs, paths } = current.content;
              save.mutate({ ...parsed.content, cited_seqs, paths } satisfies AdrDraftContent);
            }
          }}
        >
          <p className="tk-spec-meta">
            {current.model}
            {current.edited && " · edited"}
            {current.pull_number !== null && current.repo && ` · ${current.repo}#${current.pull_number}`}
          </p>
          <MarkdownEditor
            label="ADR draft"
            hint="Markdown"
            value={text}
            onChange={(next) => setEdit({ draftId: current.id, text: next })}
            rows={phone ? 14 : 24}
            foot='Keep the sections: "# Title", "## Context", "## Options" ("### Option", "(chosen)" after the one taken, "- Pro:" / "- Con:"), "## Decision", "## Consequences" ("- Positive:" / "- Negative:"), "## Open questions".'
          />
          {parsed && !parsed.ok && (
            <Callout tone="error" icon={<AlertIcon />} title="The draft cannot be saved like this" alert={false}>
              <ul className="rq-adr-problems">
                {parsed.problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            </Callout>
          )}
          {(current.content.cited_seqs.length > 0 || current.content.paths.length > 0) && (
            <p className="tk-spec-meta">
              {current.content.cited_seqs.length > 0 &&
                `Rests on ledger entries ${current.content.cited_seqs.map((seq) => `#${seq}`).join(", ")}`}
              {current.content.cited_seqs.length > 0 && current.content.paths.length > 0 && " · "}
              {current.content.paths.length > 0 && `Changed files: ${current.content.paths.join(", ")}`}
            </p>
          )}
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
              aria-disabled={!parsed?.ok || state !== "drafted" || undefined}
              onClick={(event) => {
                if (!parsed?.ok || state !== "drafted") event.preventDefault();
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
