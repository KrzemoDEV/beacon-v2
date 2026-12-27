import { useId, useState, type FormEvent } from "react";
import type { OpenQuestion } from "../../api/client";
import { MAX_REPLY_CHARS, replyLength, replyRefusal, useSendSessionMessage } from "../../sessionMessages";
import { Button } from "../ui";
import { SendIcon } from "./icons";

type Block = OpenQuestion["blocks"][number];
type Choice = Extract<Block, { kind: "choice" }>;
type Field = Exclude<Block, { kind: "text" }>;
/** What the person chose or typed for one block: option values, and the text of a field or "Other". */
type Given = { picked: string[]; text: string };

function initial(block: Block): Given {
  if (block.kind === "choice") return { picked: block.options.filter((o) => o.selected).map((o) => o.value), text: "" };
  return { picked: [], text: block.kind === "input" ? block.value : "" };
}

/** The answer to one field as omp's own `ask` result holds it; undefined leaves it out. */
function answer(block: Field, given: Given): unknown {
  const text = given.text.trim();
  if (block.kind === "input") {
    if (!text) return undefined;
    const number = block.input === "number" || block.input === "range" ? Number(text) : Number.NaN;
    return Number.isFinite(number) ? number : given.text;
  }
  const chosen = block.options.filter((o) => given.picked.includes(o.value)).map((o) => o.value);
  switch (block.answer) {
    case "many":
      return text ? [...chosen, text] : chosen;
    case "yesno":
      return chosen.length ? chosen[0] === "true" : undefined;
    default:
      return text || chosen[0];
  }
}

const INPUT_TYPES = ["number", "date", "email", "url"];

function ChoiceField({ block, given, onChange }: { block: Choice; given: Given; onChange: (next: Given) => void }) {
  const name = useId();
  const many = block.answer === "many" || block.answer === "flag";
  function pick(value: string, checked: boolean) {
    if (!many) onChange({ picked: [value], text: "" });
    else onChange({ ...given, picked: checked ? [...given.picked, value] : given.picked.filter((v) => v !== value) });
  }
  return (
    <fieldset className="sess-question-field">
      <legend>{block.label}</legend>
      {block.options.map((option) => (
        <label key={option.value} className="sess-question-option">
          <input
            type={many ? "checkbox" : "radio"}
            name={name}
            checked={given.picked.includes(option.value)}
            onChange={(event) => pick(option.value, event.target.checked)}
          />
          <span>{option.label}</span>
        </label>
      ))}
      {block.other && (
        <input
          type="text"
          className="ui-field-input"
          aria-label={`Other: ${block.label}`}
          placeholder="Other (type your own)"
          value={given.text}
          // A radio group holds one answer: typing one takes the place of the option chosen.
          onChange={(event) => onChange({ picked: many ? given.picked : [], text: event.target.value })}
        />
      )}
    </fieldset>
  );
}

/**
 * The question an omp session waits on, as the controls of its `ask` form, in the form's order.
 * The answer goes as a reply (`User answers:` and the values as JSON, the shape omp's own result
 * has): it closes the form in the terminal and the session goes on with it. Everything shown is
 * the machine's text, as text.
 */
export function QuestionForm({
  sessionId,
  tool,
  question,
  disabled,
  mobile,
}: {
  sessionId: string;
  tool: string;
  question: OpenQuestion;
  /** Reply is off for this session; the page says why. */
  disabled: boolean;
  /** The phone's layout: Send is a full-width, 44 px button. */
  mobile: boolean;
}) {
  const send = useSendSessionMessage(sessionId);
  const [given, setGiven] = useState(() => question.blocks.map(initial));
  const [sent, setSent] = useState(false);

  const entries: [string, unknown][] = [];
  question.blocks.forEach((block, i) => {
    if (block.kind === "text") return;
    const value = answer(block, given[i]);
    if (value !== undefined) entries.push([block.name, value]);
  });
  const empty = entries.every(([, value]) => Array.isArray(value) && value.length === 0);
  const values = Object.fromEntries(entries);
  let reply = `User answers:\n${JSON.stringify(values, null, 2)}`;
  if (replyLength(reply) > MAX_REPLY_CHARS) reply = `User answers:\n${JSON.stringify(values)}`;
  const over = replyLength(reply) > MAX_REPLY_CHARS;

  function change(index: number, next: Given) {
    setGiven((current) => current.map((g, i) => (i === index ? next : g)));
    setSent(false);
    if (send.isError) send.reset();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (disabled || empty || over || sent || send.isPending) return;
    send.mutate(reply, { onSuccess: () => setSent(true) });
  }

  return (
    <form className="sess-question" onSubmit={submit}>
      <fieldset className="sess-question-blocks" disabled={disabled}>
        {question.blocks.map((block, i) => {
          if (block.kind === "text") {
            const Tag = block.pre ? "pre" : "p";
            return <Tag key={i}>{block.text}</Tag>;
          }
          if (block.kind === "choice") {
            return <ChoiceField key={i} block={block} given={given[i]} onChange={(next) => change(i, next)} />;
          }
          const shared = {
            className: "ui-field-input",
            value: given[i].text,
            onChange: (event: { target: { value: string } }) => change(i, { picked: [], text: event.target.value }),
          };
          return (
            <label key={i} className="sess-question-input">
              <span>{block.label}</span>
              {block.input === "textarea" ? (
                <textarea rows={3} data-multiline {...shared} />
              ) : (
                <input type={INPUT_TYPES.includes(block.input) ? block.input : "text"} {...shared} />
              )}
            </label>
          );
        })}
      </fieldset>
      <Button
        type="submit"
        variant="primary"
        size={mobile ? "lg" : "md"}
        block={mobile}
        icon={<SendIcon />}
        loading={send.isPending}
        disabled={disabled || empty || over || sent}
      >
        Send answer
      </Button>
      {over && <p role="alert" className="sess-reply-error">{`The answer is over the ${MAX_REPLY_CHARS} character limit.`}</p>}
      {send.error && <p role="alert" className="sess-reply-error">{replyRefusal(send.error, tool)}</p>}
      {/* Always in the page, so the screen reader announces the text when it appears. */}
      <p role="status" className="sess-question-sent">
        {sent ? "Answer queued. The session gets it within seconds." : ""}
      </p>
    </form>
  );
}
