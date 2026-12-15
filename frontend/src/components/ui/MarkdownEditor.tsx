import { useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { parseMarkdown } from "../../eventText";
import { useIsMobile } from "../../useIsMobile";
import { Markdown } from "../Markdown";
import { editFor, type MarkdownAction } from "./markdownEdit";
import { SegmentedTabs, type SegmentedItem } from "./SegmentedTabs";

/** Two columns of at least this much each: the editor is narrower than twice that and Split is not offered. */
const SPLIT_MIN_WIDTH = 560;

export type MarkdownMode = "write" | "preview" | "split";

function Glyph({ children }: { children: ReactNode }) {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {children}
    </svg>
  );
}

// What the toolbar offers: exactly what `parseMarkdown` renders (heading, bold, code, lists,
// checklist, code block, table). Three groups, with a rule between them.
const TOOLS: { action: MarkdownAction; label: string; glyph: ReactNode; groupEnd?: boolean }[] = [
  { action: "heading", label: "Heading", glyph: <path d="M5 5v14M15 5v14M5 12h10M19 10l2-1v10" /> },
  { action: "bold", label: "Bold", glyph: <path d="M7 5h6a3.5 3.5 0 0 1 0 7H7zM7 12h7a3.5 3.5 0 0 1 0 7H7z" /> },
  { action: "code", label: "Inline code", glyph: <path d="m8 8-5 4 5 4M16 8l5 4-5 4" />, groupEnd: true },
  {
    action: "bullets",
    label: "Bulleted list",
    glyph: (
      <>
        <path d="M9 6h12M9 12h12M9 18h12" />
        <circle cx="4" cy="6" r="1" />
        <circle cx="4" cy="12" r="1" />
        <circle cx="4" cy="18" r="1" />
      </>
    ),
  },
  { action: "numbers", label: "Numbered list", glyph: <path d="M10 6h11M10 12h11M10 18h11M4 4v4M3 18h3l-3 3h3M3 11h2.5a.5.5 0 0 1 0 2H3v1" /> },
  {
    action: "checklist",
    label: "Checklist",
    glyph: (
      <>
        <rect x="3" y="4" width="6" height="6" rx="1" />
        <path d="m4.5 7 1.2 1.2L8 5.8M13 7h8M13 17h8" />
        <rect x="3" y="14" width="6" height="6" rx="1" />
      </>
    ),
    groupEnd: true,
  },
  {
    action: "codeBlock",
    label: "Code block",
    glyph: (
      <>
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="m9 10-2 2 2 2M15 10l2 2-2 2" />
      </>
    ),
  },
  {
    action: "table",
    label: "Table",
    glyph: (
      <>
        <rect x="3" y="4" width="18" height="16" rx="2" />
        <path d="M3 10h18M3 15h18M9 4v16" />
      </>
    ),
  },
];

function Preview({ value, label }: { value: string; label: string }) {
  // The same reader and renderer as the rest of the panel: what the preview shows is what the page will.
  const blocks = useMemo(() => parseMarkdown(value, { headings: true }), [value]);
  return (
    <div className="ui-md-preview" role="region" aria-label={`Preview of ${label}`}>
      {value.trim() === "" ? <p className="ui-md-preview-empty">Nothing to preview yet.</p> : <Markdown blocks={blocks} />}
    </div>
  );
}

function Toolbar({ controls, onAction }: { controls: string; onAction: (action: MarkdownAction) => void }) {
  const [stop, setStop] = useState(0);
  const buttons = useRef<(HTMLButtonElement | null)[]>([]);

  // One Tab stop for the whole toolbar; the arrow keys move inside it (the toolbar pattern).
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const last = TOOLS.length - 1;
    const to =
      event.key === "ArrowRight" ? (stop === last ? 0 : stop + 1)
      : event.key === "ArrowLeft" ? (stop === 0 ? last : stop - 1)
      : event.key === "Home" ? 0
      : event.key === "End" ? last
      : null;
    if (to === null) return;
    event.preventDefault();
    buttons.current[to]?.focus();
  }

  return (
    // The buttons take the focus; the toolbar routes the arrow keys between them.
    <div role="toolbar" aria-label="Formatting" aria-controls={controls} className="ui-md-tools" onKeyDown={onKeyDown}>
      {TOOLS.map((tool, i) => (
        <span key={tool.action} className="ui-md-tool-cell">
          <button
            ref={(node) => {
              buttons.current[i] = node;
            }}
            type="button"
            className="ui-md-tool"
            aria-label={tool.label}
            title={tool.label}
            tabIndex={i === stop ? 0 : -1}
            // Keeps the text field focused (and the keyboard up on a phone) while the button is pressed.
            onMouseDown={(event) => event.preventDefault()}
            onFocus={() => setStop(i)}
            onClick={() => onAction(tool.action)}
          >
            <Glyph>{tool.glyph}</Glyph>
          </button>
          {tool.groupEnd && <i className="ui-md-tool-rule" aria-hidden="true" />}
        </span>
      ))}
    </div>
  );
}

/**
 * A Markdown field (a task's brief, acceptance criteria, a project's review guidelines): a
 * labelled text area, a toolbar with exactly the syntax the panel renders, and three views:
 * Write, Preview and Split (source and preview side by side; the default on a desktop, absent on
 * a phone, where Write is the default). The preview is the panel's own `Markdown`, so it shows
 * what the page will, and no more than the parser reads.
 *
 * The toolbar wraps or prefixes the selection (`markdownEdit.ts`). It inserts through
 * `document.execCommand("insertText")`, which is how the browser itself types: the selection and
 * the undo stack (Ctrl/⌘+Z) keep working. Where that is missing it falls back to `setRangeText`,
 * which edits the same way but starts a new undo history. The field is controlled; the toolbar
 * never grows the text past `maxLength`.
 */
export function MarkdownEditor({
  label,
  value,
  onChange,
  hint = "Markdown",
  foot,
  maxLength,
  placeholder,
  rows = 8,
  defaultMode,
  disabled = false,
  required = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  /** The small badge after the label. */
  hint?: string;
  /** A line under the editor: what goes in it ("One checkbox per criterion"). */
  foot?: string;
  /** The longest text, shown as a count; the field stops there. */
  maxLength?: number;
  placeholder?: string;
  rows?: number;
  defaultMode?: MarkdownMode;
  disabled?: boolean;
  required?: boolean;
}) {
  const phone = useIsMobile();
  const root = useRef<HTMLDivElement>(null);
  // The editor's own width, not the window's: in a modal with a side column a 900 px window leaves
  // the editor less than two columns need. Unknown (null) where there is no ResizeObserver.
  const [width, setWidth] = useState<number | null>(null);
  useLayoutEffect(() => {
    const element = root.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const narrow = phone || (width !== null && width < SPLIT_MIN_WIDTH);

  const [chosen, setChosen] = useState<MarkdownMode>(defaultMode ?? (phone ? "write" : "split"));
  // Split needs two columns of a readable width; where they do not fit, Write is shown and Split is not offered.
  const mode = narrow && chosen === "split" ? "write" : chosen;
  const [refused, setRefused] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  const areaId = useId();
  const footId = useId();
  const modes: SegmentedItem[] = [
    { value: "write", label: "Write" },
    { value: "preview", label: "Preview" },
    ...(narrow ? [] : [{ value: "split", label: "Split" }]),
  ];

  function apply(action: MarkdownAction) {
    const field = area.current;
    if (!field || disabled) return;
    const text = field.value;
    const edit = editFor(action, text, field.selectionStart, field.selectionEnd);
    const next = text.slice(0, edit.from) + edit.insert + text.slice(edit.to);
    if (maxLength !== undefined && next.length > maxLength) {
      setRefused(true);
      return;
    }
    setRefused(false);

    field.focus();
    field.setSelectionRange(edit.from, edit.to);
    // The browser's own typing: undoable, and it fires the `input` event that `onChange` listens to.
    const typed = typeof document.execCommand === "function" && document.execCommand("insertText", false, edit.insert);
    if (!typed) {
      field.setRangeText(edit.insert, edit.from, edit.to, "end");
      onChange(field.value);
    } else if (field.value !== next) {
      field.value = next;
      onChange(next);
    }
    field.setSelectionRange(edit.selectStart, edit.selectEnd);
  }

  const count = value.length;
  const left = maxLength === undefined ? Infinity : maxLength - count;
  // The last tenth is "near": the count turns amber and is announced.
  const counting = left <= 0 ? "full" : maxLength !== undefined && left <= maxLength * 0.1 ? "near" : "ok";

  return (
    <div ref={root} className="ui-md-editor" data-mode={mode} data-disabled={disabled || undefined}>
      <div className="ui-md-head">
        <label htmlFor={areaId} className="ui-md-label">
          {label}
        </label>
        <span className="ui-md-hint">{hint}</span>
        <div className="ui-md-modes">
          <SegmentedTabs label={`${label}: view`} items={modes} value={mode} onChange={(next) => setChosen(next as MarkdownMode)} />
        </div>
      </div>
      <div className="ui-md-box">
        {mode !== "preview" && !disabled && <Toolbar controls={areaId} onAction={apply} />}
        <div className="ui-md-panes">
          <textarea
            ref={area}
            id={areaId}
            className="ui-md-source"
            // Hidden, not removed, in Preview: the text, the undo history and the label's target stay.
            hidden={mode === "preview"}
            rows={rows}
            value={value}
            maxLength={maxLength}
            placeholder={placeholder}
            disabled={disabled}
            required={required}
            spellCheck
            aria-describedby={foot || maxLength !== undefined || refused ? footId : undefined}
            onChange={(event) => {
              setRefused(false);
              onChange(event.target.value);
            }}
            // A required field that is hidden (Preview) cannot be focused to say it is empty: show it.
            onInvalid={() => setChosen("write")}
          />
          {mode !== "write" && <Preview value={value} label={label} />}
        </div>
      </div>
      {(foot || maxLength !== undefined || refused) && (
        <div id={footId} className="ui-md-foot">
          {foot && <span>{foot}</span>}
          {refused && <span role="status">That would go over the limit.</span>}
          {maxLength !== undefined && (
            <span className="ui-md-count" data-state={counting}>
              {count.toLocaleString("en")} / {maxLength.toLocaleString("en")}
              {counting === "full" && " · limit reached"}
            </span>
          )}
        </div>
      )}
      {/* Announced only near the end: a count that spoke on every key would be noise. */}
      <span className="visually-hidden" role="status">
        {counting === "ok" ? "" : counting === "full" ? "Limit reached" : `${left} ${left === 1 ? "character" : "characters"} left`}
      </span>
    </div>
  );
}

/**
 * The syntax card for a side column: what `MarkdownEditor` and the pages that show its text
 * understand, and what stays plain text. It is a list of what the parser does; keep it in step
 * with `parseMarkdown`.
 */
export function MarkdownHelp() {
  const titleId = useId();
  const rows: [string, string][] = [
    ["# Heading", "heading"],
    ["**bold**", "bold"],
    ["`code`", "code"],
    ["- item · 1. item", "lists"],
    ["- [ ] item", "checklist"],
    ["``` … ```", "code block"],
    ["| a | b |", "table"],
  ];
  return (
    <section className="ui-md-help" aria-labelledby={titleId}>
      <h2 id={titleId} className="ui-md-help-title">
        Markdown in Beacon
      </h2>
      <dl className="ui-md-help-list">
        {rows.map(([syntax, meaning]) => (
          <div key={meaning} className="ui-md-help-row">
            <dt>
              <code>{syntax}</code>
            </dt>
            <dd>{meaning}</dd>
          </div>
        ))}
      </dl>
      <p className="ui-md-help-note">Links and italics show as plain text: the panel never turns task text into a link.</p>
    </section>
  );
}
