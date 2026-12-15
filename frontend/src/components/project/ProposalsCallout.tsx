import type { Project } from "../../api/client";
import { useReviewQueue } from "../../ledger";
import { useIsMobile } from "../../useIsMobile";
import { CheckSquareIcon } from "../icons";
import { Callout, LinkButton } from "../ui";
import { proposalSummary } from "./projectView";

/**
 * The yellow callout when proposals wait for the person: how many, which subjects, and the one way
 * to act on them (Open Review). It is the Overview's one primary action.
 */
export function ProposalsCallout({ project }: { project: Project }) {
  const phone = useIsMobile();
  const queue = useReviewQueue();
  const waiting = project.pending_proposals;
  const items = (queue.data ?? []).filter((item) => item.project === project.slug);

  return (
    <Callout
      tone="accent"
      icon={<CheckSquareIcon />}
      level={2}
      title={waiting === 1 ? "1 proposal waits for you" : `${waiting} proposals wait for you`}
      actions={
        <LinkButton to={{ search: "?tab=review" }} variant="primary" size={phone ? "lg" : "md"} block={phone} icon={<CheckSquareIcon />}>
          Open Review
        </LinkButton>
      }
    >
      {queue.data ? proposalSummary(items) : "Either verdict appends an entry; nothing is edited."}
    </Callout>
  );
}
