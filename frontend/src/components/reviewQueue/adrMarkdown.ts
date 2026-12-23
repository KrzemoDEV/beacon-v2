import type { AdrDraftContent, AdrOption } from "../../api/kb";

/**
 * An ADR draft as one Markdown text, the way the operator edits it, and back.
 *
 * The text is laid out like the page Beacon publishes (`kb/adr_render.py`): `# Title`, then the
 * sections `## Context`, `## Options` (each option a `### Name`, `(chosen)` after the one taken,
 * its items `- Pro: …` and `- Con: …`), `## Decision`, `## Consequences` (`- Positive: …`,
 * `- Negative: …`) and `## Open questions` (`- …`). Context and Decision are free Markdown; the
 * lists are one item a line. The ledger entries and changed files the draft rests on are not in
 * the text: Beacon checked them against what the model was sent, so they are kept as they are.
 */

/** The fields the text holds: everything but what Beacon checked (`cited_seqs`, `paths`). */
export type AdrText = Omit<AdrDraftContent, "cited_seqs" | "paths">;

export type ParsedAdr = { ok: true; content: AdrText } | { ok: false; problems: string[] };

const CHOSEN = " (chosen)";
const SECTIONS = {
  context: "Context",
  options: "Options",
  decision: "Decision",
  consequences: "Consequences",
  "open questions": "Open questions",
} as const;
type Section = keyof typeof SECTIONS;
const SECTION_LIST = Object.values(SECTIONS).join(", ");

/** One list item on one line: a line break inside it would end the item. */
function item(text: string): string {
  return text.replace(/\s*\n\s*/g, " ").trim();
}

function bullets(items: string[], prefix = ""): string[] {
  return items.map((text) => `- ${prefix}${item(text)}`);
}

/** The draft as the editor's text. */
export function toMarkdown(content: AdrText): string {
  const options = content.options.flatMap((option) => [
    `### ${item(option.name)}${option.chosen ? CHOSEN : ""}`,
    ...bullets(option.pros, "Pro: "),
    ...bullets(option.cons, "Con: "),
    "",
  ]);
  return [
    `# ${item(content.title)}`,
    "",
    "## Context",
    "",
    content.context.trim(),
    "",
    "## Options",
    "",
    ...options,
    "## Decision",
    "",
    content.decision.trim(),
    "",
    "## Consequences",
    "",
    ...bullets(content.consequences.positive, "Positive: "),
    ...bullets(content.consequences.negative, "Negative: "),
    "",
    "## Open questions",
    "",
    ...bullets(content.open_questions),
    "",
  ].join("\n");
}

/** `- <label>: text` → text when the label matches (any case), else null. */
function labelled(text: string, label: string): string | null {
  // nosemgrep: detect-non-literal-regexp -- pattern built from code constants or escaped input, no ReDoS surface
  const match = new RegExp(`^${label}:\\s*(.*)$`, "i").exec(text);
  return match ? match[1].trim() : null;
}

/** The editor's text as a draft, or what is wrong with it, line by line. */
export function fromMarkdown(text: string): ParsedAdr {
  const problems: string[] = [];
  let title: string | null = null;
  let section: Section | "unknown" | null = null;
  const seen = new Set<Section>();
  const context: string[] = [];
  const decision: string[] = [];
  const options: AdrOption[] = [];
  const positive: string[] = [];
  const negative: string[] = [];
  const questions: string[] = [];

  text.split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trimEnd();
    const at = `Line ${index + 1}`;
    const blank = line.trim() === "";

    const h1 = /^#\s+(.+)$/.exec(line);
    if (h1) {
      if (title !== null || section !== null) problems.push(`${at}: one title only, "# Title" at the top.`);
      else title = h1[1].trim();
      return;
    }
    const h2 = /^##\s+(.+)$/.exec(line);
    if (h2) {
      const name = h2[1].trim().toLowerCase();
      if (!(name in SECTIONS)) {
        problems.push(`${at}: "## ${h2[1].trim()}" is not a section; the sections are ${SECTION_LIST}.`);
        section = "unknown";
        return;
      }
      section = name as Section;
      if (seen.has(section)) problems.push(`${at}: "## ${SECTIONS[section]}" appears twice.`);
      seen.add(section);
      return;
    }

    if (section === "context" || section === "decision") {
      (section === "context" ? context : decision).push(raw);
      return;
    }
    if (blank || section === "unknown") return;
    if (section === null) {
      problems.push(`${at}: text before the first "## " section.`);
      return;
    }

    // "- text" or a bare "-" (an item emptied while editing).
    const bulletMatch = /^\s*[-*](?:\s+(.*))?$/.exec(line);
    const bullet = bulletMatch ? (bulletMatch[1] ?? "") : null;
    if (section === "options") {
      const h3 = /^###\s+(.+)$/.exec(line);
      if (h3) {
        const heading = h3[1].trim();
        const chosen = heading.toLowerCase().endsWith(CHOSEN.trim());
        const name = chosen ? heading.slice(0, -CHOSEN.trim().length).trim() : heading;
        options.push({ name, pros: [], cons: [], chosen });
        return;
      }
      const option = options[options.length - 1];
      if (bullet === null) {
        problems.push(`${at}: under Options, only "### Option" headings and "- Pro:" / "- Con:" items.`);
        return;
      }
      if (!option) {
        problems.push(`${at}: a pro or con before the first "### Option".`);
        return;
      }
      const pro = labelled(bullet, "pro");
      const con = labelled(bullet, "con");
      if (pro !== null) {
        if (pro) option.pros.push(pro);
      } else if (con !== null) {
        if (con) option.cons.push(con);
      } else problems.push(`${at}: start the item with "Pro:" or "Con:".`);
      return;
    }
    if (bullet === null) {
      problems.push(`${at}: under ${SECTIONS[section]}, one "- " item a line.`);
      return;
    }
    if (section === "consequences") {
      const good = labelled(bullet, "positive");
      const bad = labelled(bullet, "negative");
      if (good !== null) {
        if (good) positive.push(good);
      } else if (bad !== null) {
        if (bad) negative.push(bad);
      } else problems.push(`${at}: start the item with "Positive:" or "Negative:".`);
      return;
    }
    if (bullet.trim()) questions.push(bullet.trim());
  });

  if (title === null || title === "") problems.unshift('The draft needs a title: a first line "# Title".');
  if (problems.length > 0) return { ok: false, problems };
  return {
    ok: true,
    content: {
      title: title ?? "",
      context: context.join("\n").trim(),
      options,
      decision: decision.join("\n").trim(),
      consequences: { positive, negative },
      open_questions: questions,
    },
  };
}
