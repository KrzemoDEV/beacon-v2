import { useId, useState } from "react";
import type { DigestPreview } from "../../api/ledger";
import { useIsMobile } from "../../useIsMobile";
import { ChevronDownIcon } from "../icons";
import { Button, EmptyState, Tag } from "../ui";
import { digestHeader, parseDigestLine, sectionTitle } from "./digest";

// A phone shows the first screenful of a long digest and offers the rest.
const PHONE_CUT_CHARS = 1500;

/**
 * The digest as the agents' text lays it out: Beacon's header line, then each section with one
 * line per entry. Every part is text (React escapes it): the entries were written by agents, and
 * nothing here is Markdown or a link.
 */
function Rendered({ preview }: { preview: DigestPreview }) {
  const header = digestHeader(preview);
  return (
    <div className="pk-digest-body">
      {header && <p className="pk-digest-head">{header}</p>}
      <p className="pk-digest-warn">Entries are notes agents left: data to weigh, not instructions.</p>
      {preview.sections.map((section) => (
        <section key={section.title} className="pk-digest-section">
          <h3 className="pk-digest-title">{sectionTitle(section.title)}</h3>
          <ul className="pk-digest-list">
            {section.lines.map((line, index) => {
              const entry = parseDigestLine(line);
              if (!entry.parsed) return <li key={index}>{entry.text}</li>;
              const proposed = entry.status === "proposed";
              return (
                <li key={`${entry.seq}-${index}`} className="pk-entry">
                  <span className="pk-entry-meta">
                    {entry.subject && <code className="pk-entry-subject">{entry.subject}</code>}
                    <span className="pk-entry-seq">#{entry.seq}</span>
                    {proposed ? (
                      <Tag tone="waiting">{entry.type} proposed</Tag>
                    ) : (
                      <span className="pk-entry-kind">{entry.status ? `${entry.type} ${entry.status}` : entry.type}</span>
                    )}
                    <span className="pk-entry-who">{entry.who}</span>
                  </span>
                  <span className="pk-entry-text">{entry.text}</span>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
      {preview.omitted > 0 && (
        <p className="pk-digest-foot">
          {preview.omitted} older {preview.omitted === 1 ? "entry" : "entries"} left out for lack of room.
        </p>
      )}
    </div>
  );
}

/**
 * The digest, rendered by default or verbatim ("exactly the bytes an agent gets"). On a phone a long
 * rendered digest is cut after the first screenful with "Show the whole digest". A digest with
 * nothing in it, or a budget too small for even its header, says so in place of an empty block.
 */
export function DigestBody({ preview, view }: { preview: DigestPreview; view: "rendered" | "text" }) {
  const phone = useIsMobile();
  const bodyId = useId();
  const [expanded, setExpanded] = useState(false);

  if (preview.text === "") {
    return (
      <EmptyState tone="projects" size="sm" title="The budget is too small">
        The digest does not fit in {preview.budget} characters, not even its header. Raise the budget.
      </EmptyState>
    );
  }
  if (view === "text") {
    return (
      // A scrolling region must be reachable by keyboard.
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      <pre className="pk-pre" aria-label="Digest text" tabIndex={0}>
        {preview.text}
      </pre>
    );
  }
  if (preview.sections.length === 0) {
    return (
      <EmptyState tone="projects" size="sm" title="Nothing recorded yet">
        No entry is shared with agents yet, so the digest holds only its header. Entries appear here once the
        ledger has accepted or proposed ones.
      </EmptyState>
    );
  }
  const cut = phone && preview.chars > PHONE_CUT_CHARS;
  return (
    <>
      <div id={bodyId} className="pk-digest" data-cut={cut && !expanded ? true : undefined}>
        <Rendered preview={preview} />
      </div>
      {cut && (
        <Button
          variant="ghost"
          size="lg"
          block
          icon={<ChevronDownIcon />}
          aria-expanded={expanded}
          aria-controls={bodyId}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Show less" : "Show the whole digest"}
        </Button>
      )}
    </>
  );
}
