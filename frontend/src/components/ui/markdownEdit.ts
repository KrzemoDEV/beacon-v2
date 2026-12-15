/**
 * What the MarkdownEditor's toolbar does to the text, as pure functions of (text, selection):
 * each returns the one replacement to make and where the selection goes afterwards. Only syntax
 * that `parseMarkdown` (eventText.ts) renders is offered: headings, bold, inline code, lists,
 * task lists, fenced code and pipe tables. There is no italic and no link: the panel shows
 * those as plain text.
 */
export type MarkdownAction = "heading" | "bold" | "code" | "bullets" | "numbers" | "checklist" | "codeBlock" | "table";

export type Edit = {
  /** Replace `text.slice(from, to)` with `insert`... */
  from: number;
  to: number;
  insert: string;
  /** ...then select this range of the new text. */
  selectStart: number;
  selectEnd: number;
};

const BULLET = /^\s*[-*+]\s+(?!\[[ xX]\]\s)/;
const NUMBER = /^\s*\d+[.)]\s+/;
const CHECK = /^\s*[-*+]\s+\[[ xX]\]\s+/;
// An existing list marker (and a task box after it) is replaced, never stacked.
const ANY_MARKER = /^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?/;
const HEADING = /^(#{1,6})\s+/;

/** The start of the first and the end of the last line the selection touches. */
function lineBounds(text: string, start: number, end: number): [number, number] {
  // (`lastIndexOf` clamps a negative start to 0: at 0 it would find a line break that is *after* the caret.)
  const from = start === 0 ? 0 : text.lastIndexOf("\n", start - 1) + 1;
  // A selection that ends right after a line break does not include the next line.
  const last = end > start && text[end - 1] === "\n" ? end - 1 : end;
  const found = text.indexOf("\n", last);
  return [from, found < 0 ? text.length : found];
}

function replaceLines(text: string, start: number, end: number, change: (lines: string[]) => string[]): Edit {
  const [from, to] = lineBounds(text, start, end);
  const lines = text.slice(from, to).split("\n");
  const insert = change(lines).join("\n");
  const collapsed = start === end;
  // A caret stays on its line, moved by what was added in front of it; a range is selected whole.
  const caret = Math.max(from, start + (insert.length - (to - from)));
  return {
    from,
    to,
    insert,
    selectStart: collapsed ? caret : from,
    selectEnd: collapsed ? caret : from + insert.length,
  };
}

/** The lines the action applies to: the non-blank ones, or the one line when all are blank. */
function targets(lines: string[]): Set<number> {
  const filled = lines.flatMap((line, i) => (line.trim() === "" ? [] : [i]));
  return new Set(filled.length > 0 ? filled : [0]);
}

function toggleList(text: string, start: number, end: number, has: RegExp, prefix: (n: number) => string): Edit {
  return replaceLines(text, start, end, (lines) => {
    const chosen = targets(lines);
    const allHave = [...chosen].every((i) => has.test(lines[i]));
    let n = 0;
    return lines.map((line, i) => {
      if (!chosen.has(i)) return line;
      const indent = ANY_MARKER.exec(line)?.[1] ?? /^\s*/.exec(line)![0];
      const bare = line.replace(ANY_MARKER, "$1");
      n += 1;
      return allHave ? bare : `${indent}${prefix(n)}${bare.slice(indent.length)}`;
    });
  });
}

/** none or `#` -> `##` -> `###` -> none: two levels are enough for a task's brief. */
function heading(text: string, start: number, end: number): Edit {
  return replaceLines(text, start, end, (lines) => {
    const chosen = targets(lines);
    const level = HEADING.exec(lines[[...chosen][0]])?.[1].length ?? 0;
    const next = level === 0 || level === 1 ? 2 : level === 2 ? 3 : 0;
    return lines.map((line, i) => {
      if (!chosen.has(i)) return line;
      const bare = line.replace(HEADING, "");
      return next === 0 ? bare : `${"#".repeat(next)} ${bare}`;
    });
  });
}

/**
 * Wraps the selection in `mark`, or unwraps it when it already is. `parseMarkdown` reads bold and
 * code one line at a time, so a selection over several lines is wrapped line by line (blank
 * lines and the space at a selection's edges stay outside the marks, as `**` next to a space is
 * not bold).
 */
function wrap(text: string, start: number, end: number, mark: string, placeholder: string): Edit {
  const selected = text.slice(start, end);
  const n = mark.length;

  if (selected === "") {
    return { from: start, to: end, insert: mark + placeholder + mark, selectStart: start + n, selectEnd: start + n + placeholder.length };
  }
  // Already marked, outside the selection (`**|word|**`) or inside it (`|**word**|`): take the marks off.
  if (start >= n && text.slice(start - n, start) === mark && text.slice(end, end + n) === mark) {
    return { from: start - n, to: end + n, insert: selected, selectStart: start - n, selectEnd: end - n };
  }
  if (selected.length >= 2 * n && selected.startsWith(mark) && selected.endsWith(mark)) {
    const inner = selected.slice(n, selected.length - n);
    return { from: start, to: end, insert: inner, selectStart: start, selectEnd: start + inner.length };
  }

  const lines = selected.split("\n");
  const insert = lines
    .map((line) => {
      const body = line.trim();
      if (body === "") return line;
      const lead = line.slice(0, line.indexOf(body));
      return `${lead}${mark}${body}${mark}${line.slice(lead.length + body.length)}`;
    })
    .join("\n");
  if (lines.length === 1) {
    // One line: the words stay selected (inside the marks), so the same button takes the marks off again.
    const body = selected.trim();
    const inner = start + selected.indexOf(body) + n;
    return { from: start, to: end, insert, selectStart: inner, selectEnd: inner + body.length };
  }
  return { from: start, to: end, insert, selectStart: start, selectEnd: start + insert.length };
}

/** A fence has to start its own line: add the line break the surroundings lack. */
function block(text: string, start: number, end: number, make: (selected: string) => { body: string; select: [number, number] }): Edit {
  const lead = start > 0 && text[start - 1] !== "\n" ? "\n" : "";
  const trail = end < text.length && text[end] !== "\n" ? "\n" : "";
  const { body, select } = make(text.slice(start, end));
  const origin = start + lead.length;
  return {
    from: start,
    to: end,
    insert: lead + body + trail,
    selectStart: origin + select[0],
    selectEnd: origin + select[1],
  };
}

const FENCE = "```";
const TABLE = "| Column | Column |\n| --- | --- |\n| Cell | Cell |";

/** The edit that `action` makes to `text` with `start`..`end` selected. */
export function editFor(action: MarkdownAction, text: string, start: number, end: number): Edit {
  switch (action) {
    case "heading":
      return heading(text, start, end);
    case "bold":
      return wrap(text, start, end, "**", "bold");
    case "code":
      // Inline code cannot hold a line break: over several lines it is a block.
      return text.slice(start, end).includes("\n") ? editFor("codeBlock", text, start, end) : wrap(text, start, end, "`", "code");
    case "bullets":
      return toggleList(text, start, end, BULLET, () => "- ");
    case "numbers":
      return toggleList(text, start, end, NUMBER, (n) => `${n}. `);
    case "checklist":
      return toggleList(text, start, end, CHECK, () => "- [ ] ");
    case "codeBlock":
      return block(text, start, end, (selected) => {
        const head = FENCE.length + 1;
        return {
          body: `${FENCE}\n${selected}\n${FENCE}`,
          select: [head, head + selected.length],
        };
      });
    case "table":
      // A table is added after the selection, never over it.
      return block(text, end, end, () => ({ body: TABLE, select: [2, 8] }));
  }
}
