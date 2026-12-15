import { ApiError } from "../../../api/client";
import { ChevronDownIcon, ChevronRightIcon } from "../../../components/icons";
import {
  EXCLUSIONS,
  KIND_LABELS,
  KIND_TONE,
  exclusionLabel,
  sourceLink,
  splitChunk,
} from "../../../components/knowledge/memory";
import { QuarantineNote } from "../../../components/QuarantineNote";
import { SafeCopyButton } from "../../../components/SafeCopy";
import { PageError } from "../../../components/shell";
import { Button, EmptyState, FactList, FactStack, LinkButton, Skeleton, Tag } from "../../../components/ui";
import { useMemoryChunk } from "../../../kb";
import { ago } from "../../../sessions";
import { useIsMobile } from "../../../useIsMobile";

/**
 * One chunk in full: what it is (kind, number, where it came from), whether search finds it, its
 * text verbatim and the way to its neighbours in the list. The text came from a session, an entry
 * or a page: it is shown as text in a block, never as Markdown or links. A chunk that no longer
 * exists (its source was cut again or removed) says so instead of failing.
 */
export function ChunkPanel({
  slug,
  id,
  onNewer,
  onOlder,
}: {
  slug: string;
  id: number;
  onNewer: (() => void) | null;
  onOlder: (() => void) | null;
}) {
  const phone = useIsMobile();
  const query = useMemoryChunk(slug, id);
  const data = query.data;
  const size = phone ? "lg" : "sm";

  if (query.error instanceof ApiError && query.error.status === 404) {
    return (
      <EmptyState tone="idle" title="This chunk is gone">
        Its source was cut again or removed, so the chunk no longer exists. Pick another one from the list.
      </EmptyState>
    );
  }
  if (query.error) {
    return <PageError title="Could not load this chunk" error={query.error} onRetry={() => void query.refetch()} />;
  }
  if (!data) return <Skeleton kind="row" count={3} label="Loading the chunk" />;

  const link = data.source ? sourceLink(slug, data.source) : null;
  const { title } = splitChunk(data.content, slug);
  // On a phone the chunk is a page of its own, and the project's header (the page's h1) is not there.
  const Title = phone ? "h1" : "h3";
  return (
    <article className="pk-detail" aria-label={`Chunk ${id}`}>
      <p className="pk-detail-kind pk-kicker pk-hue" data-tone={KIND_TONE[data.kind]}>
        {KIND_LABELS[data.kind]} · chunk {data.chunk_no}
      </p>
      <Title className="pk-detail-title">{title}</Title>
      <div className="pk-tags">
        {data.embedded ? <Tag tone="done">embedded</Tag> : <Tag tone="waiting">waiting for the worker</Tag>}
        {data.excluded.length === 0 ? (
          <Tag tone="done">found by search</Tag>
        ) : (
          <Tag tone="error">{exclusionLabel(data.excluded)}</Tag>
        )}
      </div>
      <FactList labelWidth={88}>
        <FactStack layout={phone ? "stack" : "row"}
          label="Source"
          mono
          value={title}
          action={
            link && (
              <LinkButton to={link.to} variant="ghost" size={size} icon={<ChevronRightIcon />}>
                {link.label}
              </LinkButton>
            )
          }
        />
        <FactStack layout={phone ? "stack" : "row"} label="Written" mono value={<time dateTime={data.source_at}>{ago(data.source_at)} ago</time>} />
        <FactStack layout={phone ? "stack" : "row"}
          label="Embedding"
          value={data.embedded ? "embedded" : "not yet: the worker embeds it on its next pass"}
        />
        {data.excluded.length > 0 && (
          <FactStack layout={phone ? "stack" : "row"}
            label="Search"
            value={data.excluded.map((reason) => (
              <span key={reason} className="pk-fact-line">
                {EXCLUSIONS[reason].why}
              </span>
            ))}
          />
        )}
        {data.quarantined_at && (
          <FactStack layout={phone ? "stack" : "row"} label="Quarantine" value={<QuarantineNote facts={data} />} />
        )}
        <FactStack layout={phone ? "stack" : "row"}
          label="Visibility"
          value={data.visibility ?? "none (only ledger entries carry one)"}
        />
        {data.source?.kind === "kb_page" && <FactStack layout={phone ? "stack" : "row"} label="Page" mono value={data.source.ref} />}
        <FactStack layout={phone ? "stack" : "row"}
          label="Chunk"
          mono
          value={`#${id}`}
          action={<SafeCopyButton value={String(id)} what="chunk number" />}
        />
      </FactList>
      {/* A scrolling region must be reachable by keyboard. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <pre className="pk-pre" aria-label={`Text of chunk ${id}`} tabIndex={0}>
        {data.content}
      </pre>
      {data.truncated && <p className="pk-note">The text is cut short here; the source has the rest.</p>}
      <div className="pk-pair">
        <Button size={size} aria-disabled={!onNewer || undefined} icon={<span className="pk-flip"><ChevronDownIcon /></span>} onClick={() => onNewer?.()}>
          Newer
        </Button>
        <Button size={size} aria-disabled={!onOlder || undefined} icon={<ChevronDownIcon />} onClick={() => onOlder?.()}>
          Older
        </Button>
      </div>
    </article>
  );
}
