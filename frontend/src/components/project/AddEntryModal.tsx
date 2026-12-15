import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { DECIDABLE, type LedgerEntry, type LedgerEntryIn, WRITABLE_TYPES, ledgerApi, newUlid } from "../../api/ledger";
import { useLedgerCurrent, useUnansweredQuestions } from "../../ledger";
import { useIsMobile } from "../../useIsMobile";
import { CheckIcon, XIcon } from "../icons";
import {
  Callout,
  ChoiceGroup,
  ChoiceRow,
  FullscreenModal,
  MarkdownEditor,
  MarkdownHelp,
  SegmentedTabs,
  Select,
  type SelectItem,
  TextField,
  TitleInput,
} from "../ui";
import { useDiscardConfirm } from "./DiscardSheet";
import { RefsPicker } from "./RefsPicker";
import { brief } from "./ledgerView";
import { refusalText } from "./refusal";
import { useRefreshProjectLedger } from "./refresh";

type EntryType = LedgerEntryIn["type"];

const TYPE_HINTS: Record<EntryType, string> = {
  finding: "Something found out that others should know.",
  decision: "Decisions and conventions are grouped by subject in Current and may become an ADR page.",
  convention: "Decisions and conventions are grouped by subject in Current and may become an ADR page.",
  question: "A question for the agents or for you; an answer links back to it.",
  answer: "Answers one of this project's open questions.",
  status: "Where things stand right now.",
  handoff: "What the next session needs to pick up.",
};

const MAX_REFS = 20;

/**
 * Add entry: a full-screen form that appends one entry to the ledger. Entries are append-only, so the
 * form says so; a wrong one is retracted later. A decision or convention may be recorded as accepted
 * at once (the person's word is the verdict) or proposed (it goes to the review queue like an agent's).
 * The form sends the text, its visibility, what it supersedes and what it refers to.
 */
export function AddEntryModal({
  slug,
  initialType,
  recent,
  onClose,
}: {
  slug: string;
  initialType: EntryType;
  /** The entries on screen: what "Refers to" offers. */
  recent: readonly LedgerEntry[];
  onClose: () => void;
}) {
  const phone = useIsMobile();
  const refresh = useRefreshProjectLedger();
  const [type, setType] = useState<EntryType>(initialType);
  const [subject, setSubject] = useState("");
  const [summary, setSummary] = useState("");
  const [details, setDetails] = useState("");
  const [accepted, setAccepted] = useState(true);
  const [visibility, setVisibility] = useState<LedgerEntryIn["visibility"]>("shared");
  // null: not chosen yet, so what is in force on the subject is offered.
  const [superseding, setSuperseding] = useState<string | null>(null);
  const [answers, setAnswers] = useState("none");
  const [refs, setRefs] = useState<string[]>([]);

  const decidable = DECIDABLE.has(type);
  const questions = useUnansweredQuestions(slug, type === "answer");
  const inForce = useLedgerCurrent(slug).data?.find((item) => item.subject === subject.trim())?.accepted ?? null;
  const supersedes = superseding ?? inForce?.id ?? "none";

  const typed = summary.trim() !== "" || details.trim() !== "" || subject.trim() !== "" || refs.length > 0;
  const { confirmDiscard, sheet } = useDiscardConfirm("What you typed in this entry is not saved anywhere else.");

  const append = useMutation({
    mutationFn: () =>
      ledgerApi.append(slug, {
        id: newUlid(),
        type,
        summary: summary.trim(),
        body: details.trim() ? [{ kind: "text", text: details }] : [],
        subject: decidable ? subject.trim() : null,
        // A human's decision may be recorded as accepted at once; an agent's never is.
        status: decidable ? (accepted ? "accepted" : "proposed") : null,
        visibility,
        supersedes: decidable && supersedes !== "none" ? [supersedes] : [],
        answers: type === "answer" && answers !== "none" ? answers : null,
        refs,
      }),
    onSuccess: async () => {
      await refresh();
      onClose();
    },
  });

  const missing =
    summary.trim() === "" || (decidable && subject.trim() === "") || (type === "answer" && answers === "none");

  const supersedeOptions: SelectItem[] = [
    { value: "none", label: subject.trim() ? `nothing in force on ${subject.trim()}` : "nothing" },
    ...(inForce ? [{ value: inForce.id, label: `#${inForce.seq} ${brief(inForce.summary, 60)}` }] : []),
  ];
  const questionOptions: SelectItem[] = [
    { value: "none", label: "Pick a question" },
    ...(questions.data ?? []).map((q) => ({ value: q.id, label: `#${q.seq} ${brief(q.summary, 60)}` })),
  ];
  const byId = new Map(recent.map((entry) => [entry.id, entry]));

  const aside = (
    <>
      {type === "answer" && (
        <section className="proj-aside-card" aria-label="Answers">
          <Select label="Answers" value={answers} onChange={setAnswers} options={questionOptions} block />
          <p className="proj-hint">
            {questions.isError
              ? "The open questions could not be read. Try again in a moment."
              : questions.isPending
                ? "Reading this project's unanswered questions…"
                : "Lists this project's unanswered questions as “#seq summary”; the answer links to the one you pick."}
          </p>
        </section>
      )}
      <section className="proj-aside-card" aria-labelledby="proj-recorded">
        <h2 id="proj-recorded" className="proj-aside-title">
          How it is recorded
        </h2>
        {decidable && (
          <div className="proj-aside-field">
            <ChoiceGroup label="Status" value={accepted ? "accepted" : "proposed"} onChange={(v) => setAccepted(v === "accepted")}>
              <ChoiceRow
                value="accepted"
                tone="done"
                label="Accepted"
                description="Recorded as decided now; it is in force at once"
              />
              <ChoiceRow
                value="proposed"
                tone="review"
                label="Proposed"
                description="Goes to the review queue like an agent's proposal"
              />
            </ChoiceGroup>
          </div>
        )}
        <div className="proj-aside-field">
          <span className="proj-aside-label">Visibility</span>
          <SegmentedTabs
            label="Visibility"
            fill
            value={visibility}
            onChange={(v) => setVisibility(v as LedgerEntryIn["visibility"])}
            items={[
              { value: "shared", label: "Shared" },
              { value: "private", label: "Private" },
            ]}
          />
          <p className="proj-hint">Shared goes to every agent. Private stays in the panel and is never given to agents.</p>
        </div>
        {decidable && (
          <div className="proj-aside-field">
            <Select
              label="Supersedes"
              value={supersedes}
              onChange={setSuperseding}
              options={supersedeOptions}
              block
            />
            <p className="proj-hint">Filled in when the subject already has an accepted entry.</p>
          </div>
        )}
        <div className="proj-aside-field">
          <span className="proj-aside-label">Refers to</span>
          <ul className="proj-ref-chips" aria-label="Entries referred to">
            {refs.map((id) => {
              const entry = byId.get(id);
              const name = entry ? `#${entry.seq} ${entry.type}` : "an earlier entry";
              return (
                <li key={id} className="proj-ref-chip">
                  <span>{name}</span>
                  <button
                    type="button"
                    className="proj-ref-remove"
                    aria-label={`Remove ${name}`}
                    onClick={() => setRefs(refs.filter((r) => r !== id))}
                  >
                    <XIcon />
                  </button>
                </li>
              );
            })}
            <li>
              <RefsPicker
                entries={recent}
                chosen={refs}
                disabled={refs.length >= MAX_REFS}
                onPick={(entry) => setRefs([...refs, entry.id])}
              />
            </li>
          </ul>
          <p className="proj-hint">Entries this one builds on; agents see the links in their digest.</p>
        </div>
      </section>
      <MarkdownHelp />
    </>
  );

  return (
    <>
      <FullscreenModal
        open
        title="Add a ledger entry"
        subtitle={phone ? undefined : `${slug} · appended for good: a wrong entry is retracted, never edited`}
        onCancel={onClose}
        dirty={typed}
        confirmDiscard={confirmDiscard}
        shortcutHint="Ctrl / ⌘ + Enter appends"
        primary={{
          label: "Append entry",
          shortLabel: "Append",
          icon: <CheckIcon />,
          disabled: missing,
          loading: append.isPending,
          onClick: () => append.mutate(),
        }}
        aside={aside}
      >
        <div className="proj-form">
          {append.error && (
            <Callout tone="error" alert title="The entry was not appended">
              {refusalText(append.error, {
                project_archived: "This project is archived: its ledger is read-only. Unarchive it to add entries.",
                secret_detected: "The text looks like it holds a secret (a key or a token). Take it out and try again.",
              })}
            </Callout>
          )}
          <div className="proj-field">
            <span className="proj-aside-label" id="proj-type-label">
              Type
            </span>
            <div className="proj-scroll-x">
              <SegmentedTabs
                label="Type"
                value={type}
                onChange={(v) => setType(v as EntryType)}
                items={WRITABLE_TYPES.map((t) => ({ value: t, label: t.charAt(0).toUpperCase() + t.slice(1) }))}
              />
            </div>
            <p className="proj-hint">{TYPE_HINTS[type]}</p>
          </div>
          {decidable && (
            <TextField
              label="Subject"
              value={subject}
              maxLength={200}
              placeholder="db/pool"
              hint="The key Current groups by, like db/pool. Only for decisions and conventions."
              onChange={(value) => {
                setSubject(value);
                // What was in force on the old subject is not offered for the new one: its id must not ride along.
                setSuperseding(null);
              }}
            />
          )}
          <TitleInput
            label="Summary"
            value={summary}
            maxLength={200}
            hint="Summary: one line, up to 200 characters; the list shows it."
            onChange={setSummary}
            enterKeyHint="done"
          />
          <MarkdownEditor
            label="Details"
            hint="Markdown · optional"
            value={details}
            onChange={setDetails}
            maxLength={8000}
            rows={phone ? 7 : 9}
            foot="Stored as the entry's text; agents read it in full, the list shows the first lines."
          />
        </div>
      </FullscreenModal>
      {sheet}
    </>
  );
}
