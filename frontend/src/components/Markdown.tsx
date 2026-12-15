import { useId, useMemo, useState, type ReactNode } from "react";
import { parseMarkdown, type Block, type Inline } from "../eventText";
import { ShowMoreButton } from "./ShowMoreButton";

// --- markdown tokens as React elements ----------------------------------------------------
// The parser (eventText.ts) returns tokens, never markup; each one becomes a
// text node or an element created here, so nothing in a message is HTML and
// no link is ever built from the text.

export function Inlines({ inlines }: { inlines: Inline[] }) {
  return (
    <>
      {inlines.map((inline, i) => {
        if (inline.kind === "bold") return (
            <strong key={i}>
              <Inlines inlines={inline.children} />
            </strong>
          );
        if (inline.kind === "code") return <code key={i}>{inline.text}</code>;
        return inline.text;
      })}
    </>
  );
}

// What a page may do with task-list items (`- [ ] text`): `ticked` says which are met
// (the text's own boxes decide when it is not given: on the server a criterion's state
// is stored apart from the text); `onToggle` makes the boxes clickable. Without it
// they are read-only.
type TaskProps = { onToggle?: (n: number) => void; ticked?: ReadonlySet<number> };

// `tail` is what ends the text (the cut mark): inside the last paragraph or
// list item, so it follows the words on the same line.
function BlockView({ block, tail, onToggle, ticked }: { block: Block; tail?: ReactNode } & TaskProps) {
  switch (block.kind) {
    case "heading": {
      // The page's own headings sit above: a card's title is an h2, so the
      // text's `#` is an h3, and the deepest levels share h6.
      const Heading = `h${Math.min(block.level + 2, 6)}` as "h3" | "h4" | "h5" | "h6";
      return (
        <Heading>
          <Inlines inlines={block.inlines} />
          {tail}
        </Heading>
      );
    }
    case "paragraph":
      return (
        <p>
          <Inlines inlines={block.inlines} />
          {tail}
        </p>
      );
    case "list": {
      const items = block.items.map((item, i) => {
        const task = block.tasks?.[i];
        const end = i === block.items.length - 1 && tail;
        if (!task) {
          return (
            <li key={i}>
              <Inlines inlines={item} />
              {end}
            </li>
          );
        }
        return (
          <li key={i} className="md-task">
            <label>
              <input
                type="checkbox"
                checked={ticked ? ticked.has(task.n) : task.checked}
                disabled={!onToggle}
                onChange={() => onToggle?.(task.n)}
              />
              <span>
                <Inlines inlines={item} />
                {end}
              </span>
            </label>
          </li>
        );
      });
      return block.ordered ? <ol>{items}</ol> : <ul>{items}</ul>;
    }
    case "table":
      return (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                {block.header.map((cell, i) => (
                  <th key={i} scope="col">
                    <Inlines inlines={cell} />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c}>
                      <Inlines inlines={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "pre":
      return (
        <pre>
          {block.text}
          {tail}
        </pre>
      );
  }
}

/** The blocks `parseMarkdown` found: paragraphs, bold, code, lists (task lists as checkboxes) and small real tables. */
export function Markdown({ blocks, tail, onToggle, ticked }: { blocks: Block[]; tail?: ReactNode } & TaskProps) {
  const last = blocks.length - 1;
  // A table has no line to end on, so the tail follows it as a line of its own.
  const tailAfter = blocks[last]?.kind === "table" ? tail : null;
  return (
    <div className="md">
      {blocks.map((block, i) => (
        <BlockView
          key={i}
          block={block}
          tail={i === last && block.kind !== "table" ? tail : undefined}
          onToggle={onToggle}
          ticked={ticked}
        />
      ))}
      {tailAfter && <p>{tailAfter}</p>}
    </div>
  );
}

// --- long text ---------------------------------------------------------------------------

/**
 * A prompt or an answer shows this many lines (about; the CSS clamps by
 * height, because a paragraph wraps) before "Show more". A text longer than
 * PROSE_CLAMP_CHARS is clamped even with few lines: one long paragraph is one line here.
 */
const PROSE_CLAMP_LINES = 12;
const PROSE_CLAMP_CHARS = 1200;

export function isLongProse(lineCount: number, charCount: number): boolean {
  return lineCount > PROSE_CLAMP_LINES || charCount > PROSE_CLAMP_CHARS;
}

/** A text exactly as it was written, in a box that wraps and scrolls, behind a native disclosure. */
export function RawText({ text }: { text: string }) {
  return (
    <details className="raw-text">
      <summary>Show raw text</summary>
      <pre>{text}</pre>
    </details>
  );
}

/**
 * Untrusted text written by a session or a human (a task's result, brief),
 * shown as formatted Markdown with the original one click away. A long text
 * is clamped until "Show more". The text is read by the same small parser as
 * a session's messages, so nothing in it becomes markup or a link. `ticked` is
 * passed on to `Markdown`: which task-list items are met.
 */
export function MarkdownText({ text, ticked }: { text: string; ticked?: ReadonlySet<number> }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const blocks = useMemo(() => parseMarkdown(text, { headings: true }), [text]);
  const clamped = isLongProse(text.split("\n").length, text.length);

  return (
    <div className="md-text">
      <div id={id} className={clamped && !open ? "prose prose-clamped" : "prose"}>
        <Markdown blocks={blocks} ticked={ticked} />
      </div>
      {clamped && (
        <ShowMoreButton
          open={open}
          controls={id}
          onToggle={() => setOpen(!open)}
          label="Show more"
          openLabel="Show less"
        />
      )}
      <RawText text={text} />
    </div>
  );
}
