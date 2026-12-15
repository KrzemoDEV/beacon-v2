import { useMemo } from "react";
import { parseMarkdown, type Inline } from "../../eventText";
import { Markdown } from "../Markdown";

/*
 * Text written by the review model, a session or the owner. It becomes text nodes, bold and
 * inline code through the panel's own parser (eventText.ts): never markup, and a `[text](url)` keeps
 * its text only, so no link is ever built from it.
 */

function Inlines({ inlines }: { inlines: Inline[] }) {
  return (
    <>
      {inlines.map((inline, i) => {
        if (inline.kind === "bold") {
          return (
            <strong key={i}>
              <Inlines inlines={inline.children} />
            </strong>
          );
        }
        if (inline.kind === "code") return <code key={i}>{inline.text}</code>;
        return inline.text;
      })}
    </>
  );
}

/** One line of text in a row or a label (a finding, a criterion): inline formatting only, on one line of flow. */
export function InlineText({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  const [only] = blocks;
  if (blocks.length === 1 && only.kind === "paragraph") return <Inlines inlines={only.inlines} />;
  return <Markdown blocks={blocks} />;
}

/** A comment's or a summary's body: paragraphs, bold and code, as the parser reads them. */
export function BodyText({ text }: { text: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  return <Markdown blocks={blocks} />;
}
