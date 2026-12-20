import type { SessionDetail } from "../../api/client";
import { ago } from "../../sessions";
import { ClockIcon, TerminalIcon } from "../icons";
import { DetailHeader, MetaItem, StatusPill } from "../ui";
import { SafeCopyButton, readable } from "../SafeCopy";
import { BranchIcon, HashIcon, PlayIcon } from "./icons";
import { AckButton, QuarantinedTag, SessionMenu, whereLabel } from "./SessionBits";

/**
 * The session's head card, and the page's `h1`: its status (and "needs you"), `machine / project`,
 * and a meta line (tool, branch, when it last reported, when it started, ID). Actions: Ack when
 * it needs you, Copy ID, and the ⋯ menu with Archive (Unarchive) and Quarantine. An archived
 * session wears an "archived" pill. A phone keeps only the ⋯ menu: Ack and
 * Reply are on the callout, and the ID is in the Workspace card.
 */
export function SessionHeader({
  session: s,
  now,
  mobile,
}: {
  session: SessionDetail;
  now: number;
  mobile: boolean;
}) {
  return (
    <DetailHeader
      tone={s.stale ? "idle" : s.status}
      title={s.machine}
      subtitle={s.project ?? undefined}
      status={s.stale ? <StatusPill tone="stale" label="stale" /> : <StatusPill tone={s.status} />}
      flags={
        <>
          {s.archived_at !== null && <StatusPill tone="idle" label="archived" />}
          {s.alerting && <StatusPill tone="accent" label="needs you" />}
          <QuarantinedTag sessionId={s.session_id} />
        </>
      }
      meta={
        <>
          <MetaItem icon={<TerminalIcon />}>{s.tool}</MetaItem>
          {s.git_branch && (
            <MetaItem icon={<BranchIcon />} mono>
              {readable(s.git_branch)}
            </MetaItem>
          )}
          <MetaItem icon={<ClockIcon />} mono>
            <time dateTime={s.last_event_received_at} title={new Date(s.last_event_received_at).toLocaleString()}>
              seen {ago(s.last_event_received_at, now)} ago
            </time>
          </MetaItem>
          {!mobile && (
            <MetaItem icon={<PlayIcon />}>
              started {ago(s.first_seen_at, now)} ago{s.started_by_beacon && " by Beacon"}
            </MetaItem>
          )}
          <MetaItem icon={<HashIcon />} mono>
            {readable(s.session_id)}
          </MetaItem>
        </>
      }
      actions={
        <>
          {!mobile && s.alerting && <AckButton session={s} />}
          {!mobile && <SafeCopyButton value={s.session_id} text="Copy ID" what={`of ${whereLabel(s)}`} />}
          <SessionMenu session={s} size={mobile ? "lg" : "md"} />
        </>
      }
    />
  );
}
