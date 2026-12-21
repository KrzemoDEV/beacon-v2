import { Link } from "react-router";
import type { SessionDetail } from "../../api/client";
import { ago } from "../../sessions";
import { FolderIcon } from "../icons";
import { FactList, FactRow, SectionHeader } from "../ui";
import { SessionSection } from "./SessionSection";
import { Fragment } from "react";
import { SafeCopyButton, hasControlChars, readable } from "../SafeCopy";
import { CopyButton } from "../CopyButton";

/** A commit is shown by its first characters, as git does; the copy takes it whole. */
const SHORT_SHA = 10;

/** A path that may wrap after each slash, so it breaks between components, not in the middle of a word. */
function BreakablePath({ path }: { path: string }) {
  const parts = path.split(/(?<=\/)/);
  return (
    <>
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && <wbr />}
          {part}
        </Fragment>
      ))}
    </>
  );
}

/**
 * Where the session works: the project, the directory and the git state its hooks reported, the
 * tool, who started it and its ID. Paths, commits and the ID have a Copy button: they are pasted
 * into a terminal or an agent's chat. A session Beacon started in a terminal also gets the tmux
 * commands that watch (read-only) or join it, to run on its machine: the browser has no terminal
 * of its own, since Beacon holds no shell on any machine.
 */
export function Workspace({
  session: s,
  slug,
  now,
  flat = false,
}: {
  session: SessionDetail;
  /** The project's slug, for its link; unknown until the projects load. */
  slug: string | undefined;
  now: number;
  /** A phone: a flat section on the page, not a card. */
  flat?: boolean;
}) {
  return (
    <SessionSection
      id="workspace-title"
      flat={flat}
      header={
        <SectionHeader
          id="workspace-title"
          tone="projects"
          icon={<FolderIcon />}
          title="Workspace"
          caption="Where the session runs"
        />
      }
    >
      <FactList>
        {s.project && (
          <FactRow
            label="Project"
            value={slug ? <Link to={`/projects/${encodeURIComponent(slug)}`}>{s.project}</Link> : s.project}
          />
        )}
        {s.cwd && <FactRow label="Directory" mono value={<BreakablePath path={readable(s.cwd)} />} action={<SafeCopyButton value={s.cwd} what="directory" />} />}
        {s.git_remote && <FactRow label="Repository" mono value={<BreakablePath path={readable(s.git_remote)} />} />}
        {s.git_branch && <FactRow label="Branch" mono value={readable(s.git_branch)} />}
        {s.git_head && (
          <FactRow
            label="Commit"
            mono
            value={<span title={readable(s.git_head)}>{hasControlChars(s.git_head) ? readable(s.git_head) : s.git_head.slice(0, SHORT_SHA)}</span>}
            action={<SafeCopyButton value={s.git_head} what="commit hash" />}
          />
        )}
        {s.tmux_session && s.status !== "done" && (
          <>
            <FactRow
              label="Watch"
              mono
              value={`tmux attach -r -t ${s.tmux_session}`}
              action={<CopyButton value={`tmux attach -r -t ${s.tmux_session}`} what="watch command" />}
            />
            <FactRow
              label="Attach"
              mono
              value={`tmux attach -t ${s.tmux_session}`}
              action={<CopyButton value={`tmux attach -t ${s.tmux_session}`} what="attach command" />}
            />
          </>
        )}
        <FactRow label="Tool" value={s.tool} />
        <FactRow
          label={s.started_by_beacon ? "Started by" : "First seen"}
          value={s.started_by_beacon ? `Beacon · ${ago(s.first_seen_at, now)} ago` : `${ago(s.first_seen_at, now)} ago`}
        />
        <FactRow
          label="Session ID"
          mono
          value={readable(s.session_id)}
          action={<SafeCopyButton value={s.session_id} what="session ID" />}
        />
      </FactList>
    </SessionSection>
  );
}
