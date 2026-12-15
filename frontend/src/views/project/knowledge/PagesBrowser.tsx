import type { ReactNode } from "react";
import type { SharedPage } from "../../../api/kb";
import { ChevronDownIcon } from "../../../components/icons";
import { pageGroups } from "../../../components/knowledge/memory";
import { PageError, usePageTitle } from "../../../components/shell";
import {
  BackLink,
  Button,
  EmptyState,
  FactList,
  FactStack,
  SearchField,
  Skeleton,
  Tag,
  formatCount,
} from "../../../components/ui";
import { useKnowledgePage, useProjectKnowledge } from "../../../kb";
import { ago } from "../../../sessions";
import { useIsMobile } from "../../../useIsMobile";
import { ExplorerShell, useExplorerParams, useListNav, type Browse } from "./Explorer";

/** "adr · accepted" or just "canonical": what kind of page it is. */
function pageKind(page: SharedPage): string {
  return page.status ? `${page.kind} · ${page.status}` : page.kind;
}

/**
 * The project's shared KB pages (the text a delegate may be offered), grouped by folder, and the
 * picked page's text and chunks. The filter, like the other views of the tab, is in the address
 * (`q`); the open page is `item`. A page's text came from the KB: it is shown as text in a block.
 */
export function PagesBrowser({
  slug,
  name,
  preview,
  counts,
}: {
  slug: string;
  name: string;
  preview: ReactNode;
  counts: Partial<Record<Browse, number>>;
}) {
  const phone = useIsMobile();
  const { item, query: filter, setItem, setQuery, setBrowse, listSearch } = useExplorerParams();
  const query = useProjectKnowledge(slug);
  const data = query.data;
  const needle = (filter ?? "").trim().toLowerCase();
  const pages = (data?.pages ?? []).filter(
    (page) =>
      needle === "" ||
      page.path.toLowerCase().includes(needle) ||
      (page.title ?? "").toLowerCase().includes(needle),
  );
  const groups = pageGroups(pages);
  // A desktop shows the first page beside the list until another is picked; a phone shows the list.
  const first = groups[0]?.pages[0];
  const selected = data?.pages.find((page) => page.path === item) ?? (phone ? null : (first ?? null));
  const listNav = useListNav(
    groups.flatMap((group) => group.pages.map((page) => page.path)),
    selected?.path ?? null,
    setItem,
  );
  // The page's own title is KB text: it stays out of the shell's title, which is fixed.
  usePageTitle(phone && selected ? "Shared page" : null);

  const listBody = (() => {
    if (query.error && !data) {
      return <PageError title="Could not load the shared pages" error={query.error} onRetry={() => void query.refetch()} />;
    }
    if (!data) return <Skeleton kind="row" count={4} label="Loading the shared pages" />;
    if (data.pages.length === 0) {
      return (
        <EmptyState tone="machines" size="sm" title="No page is shared yet">
          Add <code>visibility: shared</code> to a page&apos;s front matter in the KB; the next poll picks it up.
        </EmptyState>
      );
    }
    if (pages.length === 0) {
      return (
        <EmptyState size="sm" live title={`No shared page matches “${filter}”`}>
          Try part of the title or the path.
        </EmptyState>
      );
    }
    return (
      <ol className="pk-items" ref={listNav.list}>
        {groups.map((group) => (
          <li key={group.folder}>
            <h4 className="pk-group">
              {group.folder} · {group.pages.length}
            </h4>
            <ol className="pk-items">
              {group.pages.map((page) => {
                const waiting = page.chunks - page.embedded;
                return (
                  <li key={page.path}>
                    <button
                      type="button"
                      className="pk-chunk"
                      data-item={page.path}
                      aria-current={page.path === selected?.path ? "true" : undefined}
                      onClick={() => setItem(page.path)}
                      onKeyDown={(event) => listNav.onKeyDown(event, page.path)}
                    >
                      <span className="pk-chunk-head">
                        <span className="pk-chunk-title">{page.title ?? page.path}</span>
                        {page.shared_at && (
                          <time className="pk-chunk-time" dateTime={page.shared_at}>
                            {ago(page.shared_at)}
                          </time>
                        )}
                      </span>
                      <span className="pk-chunk-body pk-mono">{page.path}</span>
                      <span className="pk-chunk-facts">
                        <span>{pageKind(page)}</span>
                        <span>{formatCount(page.chars)} chars</span>
                        <span>
                          {page.embedded} of {page.chunks} chunks embedded
                          {waiting > 0 && " (waiting for the worker)"}
                        </span>
                      </span>
                    </button>
                  </li>
                );
              })}
            </ol>
          </li>
        ))}
      </ol>
    );
  })();

  const listColumn = (
    <>
      <SearchField
        label="Filter pages"
        placeholder="Filter by title or path"
        block
        value={filter ?? ""}
        onChange={(value) => setQuery(value === "" ? null : value)}
      />
      <div className="pk-note-stack">
        <p className="pk-note">
          Pages of this project&apos;s KB whose front matter says <code>visibility: shared</code>. Beacon keeps their
          text and offers passages of it to delegates with their task. No other page&apos;s text is kept.
        </p>
        {data && !data.embedding_enabled && (
          <p className="pk-note">
            Embeddings are off (<code>BEACON_AI_EMBED_MODEL</code>): nothing is offered to delegates until they are on.
          </p>
        )}
      </div>
      {data && (
        <p className="pk-meta-row">
          <span>
            {data.shared_total > data.pages.length
              ? `Showing ${data.pages.length} of ${data.shared_total} shared`
              : `${data.shared_total} shared`}
          </span>
          <span>
            {data.not_shared === 0
              ? "every page of the project's KB is shared"
              : `${data.not_shared} other page${data.not_shared === 1 ? "" : "s"} of the project's KB, not kept`}
          </span>
        </p>
      )}
      {listBody}
    </>
  );

  return (
    <ExplorerShell
      label="Shared pages"
      title="Shared pages"
      caption="The KB pages agents may be offered passages of"
      browse="pages"
      counts={counts}
      onBrowse={setBrowse}
      preview={preview}
      open={phone && selected !== null}
      back={<BackLink to={{ search: listSearch() }} replace>{`Shared pages · ${name}`}</BackLink>}
      list={listColumn}
      detail={
        selected === null ? (
          <EmptyState size="sm" title="Nothing to open">
            A page you pick from the list is read here, with the text Beacon keeps.
          </EmptyState>
        ) : (
          <PagePanel
            slug={slug}
            page={selected}
            onPrevious={listNav.previous}
            onNext={listNav.next}
          />
        )
      }
    />
  );
}

function PagePanel({
  slug,
  page,
  onPrevious,
  onNext,
}: {
  slug: string;
  page: SharedPage;
  onPrevious: (() => void) | null;
  onNext: (() => void) | null;
}) {
  const phone = useIsMobile();
  const size = phone ? "lg" : "sm";
  const title = page.title ?? page.path;
  // On a phone the page is a page of its own and has no project header above it: its title is the h1.
  const Title = phone ? "h1" : "h3";
  return (
    <article className="pk-detail" aria-label={title}>
      <p className="pk-detail-kind pk-kicker">{pageKind(page)}</p>
      <Title className="pk-detail-title">{title}</Title>
      <FactList labelWidth={88}>
        <FactStack layout={phone ? "stack" : "row"} label="Path" mono value={page.path} />
        {page.shared_at && (
          <FactStack layout={phone ? "stack" : "row"} label="Shared" mono value={<time dateTime={page.shared_at}>{ago(page.shared_at)} ago</time>} />
        )}
        <FactStack layout={phone ? "stack" : "row"} label="Size" mono value={`${formatCount(page.chars)} chars`} />
      </FactList>
      <PageText slug={slug} path={page.path} />
      <div className="pk-pair">
        <Button size={size} aria-disabled={!onPrevious || undefined} icon={<span className="pk-flip"><ChevronDownIcon /></span>} onClick={() => onPrevious?.()}>
          Previous
        </Button>
        <Button size={size} aria-disabled={!onNext || undefined} icon={<ChevronDownIcon />} onClick={() => onNext?.()}>
          Next
        </Button>
      </div>
    </article>
  );
}

function PageText({ slug, path }: { slug: string; path: string }) {
  const query = useKnowledgePage(slug, path);
  if (query.error) {
    return <PageError title="Could not load this page" error={query.error} onRetry={() => void query.refetch()} />;
  }
  if (!query.data) return <Skeleton kind="row" count={2} label="Loading the page" />;
  const { body, chunks } = query.data;
  return (
    <>
      <h4 className="pk-kicker">Text kept</h4>
      {/* A scrolling region must be reachable by keyboard. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
      <pre className="pk-pre" aria-label={`Text of ${path}`} tabIndex={0}>
        {body}
      </pre>
      <h4 className="pk-kicker">
        {chunks.length} chunk{chunks.length === 1 ? "" : "s"}
      </h4>
      <ol className="pk-chunks">
        {chunks.map((chunk, index) => (
          <li key={index}>
            {chunk.embedded ? <Tag tone="done">embedded</Tag> : <Tag tone="waiting">not embedded yet</Tag>}
            <pre className="pk-pre">{chunk.text}</pre>
          </li>
        ))}
      </ol>
    </>
  );
}
