import type { ReviewPage, TaskDetail } from "../../api/client";
import { readableText, safeHttpUrl, shortSha, splitPath } from "../../reviews";
import { MonitorIcon, FileIcon } from "../icons";
import { BranchIcon, HashIcon } from "../sessions/icons";
import { DetailHeader, LinkButton, MetaItem, StatusPill, Tag, taskTone } from "../ui";
import { AskAgent } from "./AskAgent";
import { LinkIcon, PullRequestIcon } from "./icons";

const PR_TONE = { open: "working", merged: "done", closed: "idle" } as const;

/** "+108 −3": the lines the pull request adds and removes, with a sign as well as a colour. */
export function Changes({ page }: { page: ReviewPage }) {
  const added = page.files.reduce((sum, f) => sum + f.additions, 0);
  const removed = page.files.reduce((sum, f) => sum + f.deletions, 0);
  return (
    <>
      <span className="rc-plus">+{added}</span> <span className="rc-minus">−{removed}</span>
    </>
  );
}

/**
 * The page's head card and its `h1`: the task's status and the pull request's, the task's title with
 * the repository, and a meta line of the facts of this review (task, branch, head commit, size,
 * who did the work). Actions: ask the agent, open the pull request on GitHub.
 */
export function ReviewHeader({
  page,
  task,
  phone,
}: {
  page: ReviewPage;
  task: TaskDetail | undefined;
  phone: boolean;
}) {
  const { pr } = page;
  const href = safeHttpUrl(pr.url);
  const repoName = page.repo ? readableText(splitPath(page.repo).name) : undefined;
  const files = page.files.length;
  const session = page.consult_session_id;
  const who = task?.machine && session ? `${task.machine} · ${session}` : (session ?? task?.machine ?? null);

  return (
    <DetailHeader
      tone={task ? taskTone(task.status) : "review"}
      title={task?.title ?? page.task_id}
      subtitle={repoName}
      status={task && <StatusPill tone={taskTone(task.status)} />}
      flags={
        <Tag tone={PR_TONE[pr.state]} icon={<PullRequestIcon />}>
          PR #{pr.number} · {pr.state}
        </Tag>
      }
      meta={
        <>
          <MetaItem icon={<HashIcon />} mono>
            {page.task_id}
          </MetaItem>
          {!phone && page.base_branch && page.work_branch && (
            <MetaItem icon={<BranchIcon />} mono>
              {page.base_branch} ← {page.work_branch}
            </MetaItem>
          )}
          <MetaItem icon={<PullRequestIcon />} mono>
            head {shortSha(pr.head_sha)}
          </MetaItem>
          <MetaItem icon={<FileIcon />}>
            <Changes page={page} /> {phone ? "·" : "in"} {files} {files === 1 ? "file" : "files"}
          </MetaItem>
          {!phone && who && (
            <MetaItem icon={<MonitorIcon />} mono>
              {who}
            </MetaItem>
          )}
        </>
      }
      actions={
        phone ? (
          href && (
            <LinkButton href={href} target="_blank" variant="ghost" size="lg" iconOnly aria-label="Open on GitHub" icon={<LinkIcon />} />
          )
        ) : (
          <>
            <AskAgent taskId={page.task_id} files={page.files} sessionId={session} variant="ghost" desktopSize="md" />
            {href && (
              <LinkButton href={href} target="_blank" icon={<LinkIcon />}>
                Open on GitHub
              </LinkButton>
            )}
          </>
        )
      }
    />
  );
}
