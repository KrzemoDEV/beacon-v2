import { useId } from "react";
import type { ReviewPage } from "../../api/client";
import { findingsOf, runState, shortSha, summaryParts } from "../../reviews";
import { ListIcon, SparkleIcon } from "../icons";
import { Card, SectionHeader } from "../ui";
import { FindingRow } from "./FindingRow";
import { ModelBand, SkippedNote } from "./ModelBand";
import { BodyText } from "./ReviewText";
import { RunFacts, RunsCard } from "./SideCards";
import type { ModelRunControl } from "./useModelRun";

/**
 * Model summary (desktop): the verdict band opened up. The whole summary and how the run went on one
 * side, the findings under it, the run's facts and its history beside. Before there is a finished run
 * it is the band itself (not run, running, failed), which says what to do.
 */
export function SummaryTab({
  page,
  run,
  onJump,
}: {
  page: ReviewPage;
  run: ModelRunControl;
  onJump: (commentId: string) => void;
}) {
  const summaryId = useId();
  const findingsId = useId();
  const latest = page.runs[0];
  const finished = page.runs.find((r) => r.status === "done");
  const findings = findingsOf(page);

  if (!latest || !finished) {
    return (
      <div className="rc-columns">
        <div className="rc-main">
          <ModelBand page={page} run={run} phone={false} onJump={onJump} />
        </div>
        <div className="rc-side">
          {latest && <RunFacts page={page} run={latest} controls={run} phone={false} />}
          <RunsCard page={page} />
        </div>
      </div>
    );
  }

  const { lead, rest } = summaryParts(finished);
  const superseded = runState(finished, page.pr.head_sha) === "superseded";
  return (
    <div className="rc-columns">
      <div className="rc-main">
        <Card as="section" flush className="rc-card" aria-labelledby={summaryId}>
          <SectionHeader
            id={summaryId}
            tone="review"
            title="What the review model found"
            caption={`Its whole summary · ${finished.run_id} on ${shortSha(finished.commit_sha)}`}
            icon={<SparkleIcon />}
          />
          <div className="rc-summary">
            <p className="rc-lead">{lead || "The review finished without a summary."}</p>
            {rest.map((part, i) => (
              <BodyText key={i} text={part} />
            ))}
            {superseded && (
              <p className="rc-note" data-tone="waiting">
                This review read {shortSha(finished.commit_sha)}; the pull request is at {shortSha(page.pr.head_sha)} now, so
                its findings may be out of date.
              </p>
            )}
            <SkippedNote run={finished} page={page} />
          </div>
        </Card>
        <Card as="section" flush className="rc-card" aria-labelledby={findingsId}>
          <SectionHeader
            id={findingsId}
            tone="neutral"
            title="Findings"
            caption="Each one is a draft in the Comments tab"
            icon={<ListIcon />}
          />
          {findings.length === 0 ? (
            <p className="rc-quiet">The run drafted no comments that are still here.</p>
          ) : (
            <ol className="rc-findings" aria-label="Findings">
              {findings.map((finding) => (
                <FindingRow key={finding.comment.comment_id} finding={finding} phone={false} onJump={onJump} />
              ))}
            </ol>
          )}
        </Card>
      </div>
      <div className="rc-side">
        <RunFacts page={page} run={finished} controls={run} phone={false} />
        <RunsCard page={page} />
      </div>
    </div>
  );
}
