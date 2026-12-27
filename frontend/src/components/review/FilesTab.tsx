import type { ReactNode } from "react";
import type { ReviewFile, ReviewPage } from "../../api/client";
import { fileCounts, inDiff, liveFindings, readableText, safeHttpUrl, splitPath, type FileCount } from "../../reviews";
import { ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon } from "../icons";
import { Button, Card, EmptyState, LinkButton, ResponsiveOverlay, Tag } from "../ui";
import { AskAgent } from "./AskAgent";
import { DiffView } from "./DiffView";
import { FindingCard } from "./FindingCard";
import { LinkIcon } from "./icons";
import { PathLabel } from "./CommentsTab";
import type { ReviewParams } from "./useReviewParams";

/** What a file's row says besides its name: how it changed, and why there is no diff. */
function fileNote(file: ReviewFile): string | null {
  const bits = [file.status !== "modified" ? file.status : null, file.no_patch === "binary" ? "binary" : null, file.no_patch === "too_large" ? "too large" : null];
  return bits.filter(Boolean).join(" · ") || null;
}

/** "+14 −1": signs as well as colours. */
function Stat({ file }: { file: ReviewFile }) {
  if (file.no_patch === "binary") return null;
  return (
    <span className="rc-stat">
      <span className="rc-plus">+{file.additions}</span> <span className="rc-minus">−{file.deletions}</span>
    </span>
  );
}

/** What waits on a file: the open findings and your drafts, as words with the numbers. */
function Counts({ count }: { count: FileCount | undefined }) {
  if (!count) return null;
  return (
    <>
      {count.findings > 0 && (
        <span className="rc-count-chip" data-by="finding">
          {count.findings} {count.findings === 1 ? "finding" : "findings"}
        </span>
      )}
      {count.drafts > 0 && (
        <span className="rc-count-chip">
          {count.drafts} {count.drafts === 1 ? "draft" : "drafts"}
        </span>
      )}
    </>
  );
}

/** One file of the list: its folder, its name, how it changed and what waits on it. */
export function FileItem({
  file,
  count,
  active,
  onSelect,
}: {
  file: ReviewFile;
  count: FileCount | undefined;
  active: boolean;
  onSelect: () => void;
}) {
  const note = fileNote(file);
  return (
    <button type="button" className="rc-file" aria-current={active ? "true" : undefined} onClick={onSelect}>
      <span className="rc-file-path">
        <PathLabel path={file.path} />
      </span>
      <span className="rc-file-meta">
        {note && <span className="rc-quiet">{note}</span>}
        <Stat file={file} />
        <Counts count={count} />
      </span>
    </button>
  );
}

/**
 * Files changed: every changed file, and the selected one's diff with the findings and comments under
 * their lines. A desktop keeps the list beside the diff; a phone shows the chosen file in one row that opens the
 * list in a sheet, with Previous and Next under it.
 */
export function FilesTab({
  pullId,
  page,
  params,
  phone,
}: {
  pullId: string;
  page: ReviewPage;
  params: ReviewParams;
  phone: boolean;
}) {
  const { files } = page;
  if (files.length === 0) {
    return (
      <Card>
        <EmptyState title="This pull request changes no files.">There is nothing to read here.</EmptyState>
      </Card>
    );
  }
  const counts = fileCounts(page);
  const index = Math.max(0, files.findIndex((f) => f.path === params.file));
  const file = files[index];
  const go = (to: number) => params.chooseFile(files[to].path);

  const list = (onPick?: () => void) => (
    <ul>
      {files.map((f) => (
        <li key={f.path}>
          <FileItem
            file={f}
            count={counts.get(f.path)}
            active={f.path === file.path}
            onSelect={() => {
              params.chooseFile(f.path);
              onPick?.();
            }}
          />
        </li>
      ))}
    </ul>
  );

  const previous = () => index > 0 && go(index - 1);
  const next = () => index < files.length - 1 && go(index + 1);
  // A phone gets words and 44 px targets; a desktop the two small arrows.
  const pager = phone ? (
    <div className="rc-pager">
      <Button variant="ghost" size="lg" icon={<ChevronLeftIcon />} aria-disabled={index === 0 || undefined} onClick={previous}>
        Previous
      </Button>
      <span className="rc-mono rc-quiet">
        {index + 1} of {files.length}
      </span>
      <Button variant="ghost" size="lg" aria-disabled={index === files.length - 1 || undefined} onClick={next}>
        Next file
        <ChevronRightIcon />
      </Button>
    </div>
  ) : (
    <div className="rc-pager">
      <Button variant="ghost" size="sm" iconOnly icon={<ChevronLeftIcon />} aria-label="Previous file" aria-disabled={index === 0 || undefined} onClick={previous} />
      <span className="rc-mono rc-quiet">
        {index + 1} / {files.length}
      </span>
      <Button variant="ghost" size="sm" iconOnly icon={<ChevronRightIcon />} aria-label="Next file" aria-disabled={index === files.length - 1 || undefined} onClick={next} />
    </div>
  );

  return (
    <div className="rc-files">
      {phone ? (
        <Card className="rc-filepick-card">
          <ResponsiveOverlay
            title="Changed files"
            trigger={(props) => (
              <button type="button" {...props} className="rc-filepick" aria-label={`File ${index + 1} of ${files.length}: ${readableText(file.path)}. Change file`}>
                <span className="rc-file-path">
                  <PathLabel path={file.path} />
                </span>
                <span className="rc-file-meta">
                  {fileNote(file) && <span className="rc-quiet">{fileNote(file)}</span>}
                  <Stat file={file} />
                  <Counts count={counts.get(file.path)} />
                </span>
                <ChevronDownIcon />
              </button>
            )}
          >
            {({ close }) => <nav aria-label="Changed files" className="rc-filelist">{list(close)}</nav>}
          </ResponsiveOverlay>
          {pager}
        </Card>
      ) : (
        <Card className="rc-filelist">
          <h2 className="rc-kicker">
            Files <span className="rc-mono">{files.length}</span>
          </h2>
          <nav aria-label="Changed files">{list()}</nav>
          <p className="rc-legend">
            <span data-by="finding">line with a finding</span>
            <span data-by="you">line with your comment</span>
          </p>
        </Card>
      )}
      <FilePane pullId={pullId} page={page} file={file} params={params} phone={phone} pager={phone ? null : pager} />
      {page.files_cut && (
        <p className="rc-quiet">The pull request has more files than are listed here; open it on GitHub for the rest.</p>
      )}
    </div>
  );
}

function FilePane({
  pullId,
  page,
  file,
  params,
  phone,
  pager,
}: {
  pullId: string;
  page: ReviewPage;
  file: ReviewFile;
  params: ReviewParams;
  phone: boolean;
  pager: ReactNode;
}) {
  const link = safeHttpUrl(page.pr.url);
  const elsewhere = liveFindings(page).filter((f) => f.file === file.path && !(file.patch !== null && inDiff(file, f)));
  const filesLink = link ? `${link}/files` : null;
  return (
    <Card flush className="rc-pane" as="section" aria-label={`Changes in ${readableText(file.path)}`}>
      {!phone && (
        <header className="rc-pane-head">
          <h2 className="rc-pane-title" title={readableText(file.path)}>
            {file.previous_path && (
              <span className="rc-quiet">
                <bdi>{readableText(file.previous_path)}</bdi> →{" "}
              </span>
            )}
            <PathLabel path={file.path} />
          </h2>
          <Tag>{file.status}</Tag>
          <Stat file={file} />
          <span className="rc-grow" />
          <AskAgent
            page={page}
            target={{ path: file.path, line: null }}
          />
          {filesLink && (
            <LinkButton href={filesLink} target="_blank" variant="ghost" size="sm" icon={<LinkIcon />}>
              GitHub
            </LinkButton>
          )}
          {pager}
        </header>
      )}
      {elsewhere.length > 0 && (
        <div className="rc-elsewhere">
          <h3 className="rc-kicker">In this file, outside the diff</h3>
          {elsewhere.map((finding) => (
            <FindingCard key={finding.finding_id} page={page} finding={finding} phone={phone} level={4} />
          ))}
        </div>
      )}
      {file.patch === null ? (
        <NoDiff file={file} filesLink={filesLink} phone={phone} />
      ) : (
        <>
          <p className="rc-hint">
            {phone
              ? "Tap a line to comment. Lines scroll sideways."
              : "Point at a line and press + to draft a comment. Findings and comments sit under their lines; outdated drafts stay in the Comments tab."}
          </p>
          <DiffView key={file.path} pullId={pullId} page={page} file={file} phone={phone} target={params.file === file.path ? params.line : null} visit={params.visit} />
        </>
      )}
      {phone && page.pr.task_id !== null && (
        <div className="rc-pane-foot">
          <AskAgent
            page={page}
            target={{ path: file.path, line: null }}
            variant="secondary"
            block
            label="Ask the agent about this file"
          />
        </div>
      )}
    </Card>
  );
}

/** A file GitHub sent no diff for: the reason in words, and the way to read it on GitHub. */
function NoDiff({
  file,
  filesLink,
  phone,
}: {
  file: ReviewFile;
  filesLink: string | null;
  phone: boolean;
}) {
  return (
    <div className="rc-nodiff">
      <p className="rc-kicker">No diff to show</p>
      <p className="rc-nodiff-text">
        {file.no_patch === "binary" ? (
          <>
            <strong>Binary file.</strong> GitHub shows it in the pull request; Beacon cannot show it or draft comments on it.
          </>
        ) : file.no_patch === "too_large" ? (
          <>
            <strong>Diff too large.</strong> GitHub did not send this file's diff; read it on GitHub.
          </>
        ) : (
          <>
            <strong>No content changes.</strong> The file was {file.status}
            {file.previous_path ? ` from ${readableText(splitPath(file.previous_path).name)}` : ""} without a change to its lines.
          </>
        )}
      </p>
      {filesLink && (
        <LinkButton href={filesLink} target="_blank" size={phone ? "lg" : "md"} icon={<LinkIcon />}>
          Open on GitHub
        </LinkButton>
      )}
    </div>
  );
}
