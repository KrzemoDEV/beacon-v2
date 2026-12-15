import type { KeyboardEvent, ReactNode } from "react";
import type { MemoryKind } from "../../api/kb";
import { ago } from "../../sessions";
import { KIND_ROW_LABEL, KIND_TONE } from "./memory";

/**
 * One row of the memory list (and of a search): the kind in its hue and words, the source's title,
 * the chunk's id, its age, two lines of its text and tags (embedded or waiting, shared, hidden from
 * chat). The whole row is the button that opens the chunk; arrow keys move to the neighbours. The
 * title and the text come from sessions, entries and pages: they are plain text, clipped by the
 * layout, never markup.
 */
export function ChunkRow({
  id,
  kind,
  title,
  preview,
  at,
  score,
  tags,
  selected,
  onSelect,
  onKeyDown,
}: {
  id: number;
  kind: MemoryKind;
  title: string;
  preview: string;
  at: string;
  /** A search hit's score; a newest-first row has none. */
  score?: number;
  tags?: ReactNode;
  selected: boolean;
  onSelect: () => void;
  onKeyDown: (event: KeyboardEvent<HTMLButtonElement>) => void;
}) {
  return (
    <button
      type="button"
      className="pk-chunk"
      data-item={id}
      aria-current={selected ? "true" : undefined}
      onClick={onSelect}
      onKeyDown={onKeyDown}
    >
      <span className="pk-chunk-head">
        <span className="pk-kind pk-hue" data-tone={KIND_TONE[kind]}>
          <i className="pk-kind-swatch" aria-hidden="true" />
          {KIND_ROW_LABEL[kind]}
        </span>
        <span className="pk-chunk-title">{title}</span>
        <span className="pk-chunk-ref">
          <span className="visually-hidden">Chunk </span>#{id}
        </span>
        {score !== undefined && <span className="pk-chunk-ref">{score.toFixed(3)}</span>}
        <time className="pk-chunk-time" dateTime={at}>
          {ago(at)}
        </time>
      </span>
      <span className="pk-chunk-body">{preview}</span>
      {tags && <span className="pk-chunk-tags">{tags}</span>}
    </button>
  );
}
