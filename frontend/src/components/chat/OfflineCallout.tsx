import type { AiStatus } from "../../api/chat";
import { useCheckAiAgain } from "../../chat";
import { ago } from "../../sessions";
import { useNow } from "../../tasks";
import { useIsMobile } from "../../useIsMobile";
import { AlertIcon, RefreshIcon, SlidersIcon } from "../icons";
import { Button, Callout, LinkButton } from "../ui";

/**
 * The model endpoint does not answer: what failed, what still works (everything but asking the
 * model, and a waiting card can still be approved), and Check again, which asks the endpoint now
 * instead of taking the server's cached answer. The composer is off with the reason meanwhile.
 */
export function OfflineCallout({ ai }: { ai: AiStatus }) {
  const check = useCheckAiAgain();
  const now = useNow(5000);
  const size = useIsMobile() ? "lg" : "md";
  return (
    <Callout
      tone="error"
      title="Orchestrator offline"
      icon={<AlertIcon />}
      extra={
        <>
          Sending is off until it answers. Sessions, tasks and alerts keep working, and a waiting
          card can still be approved or rejected: running it does not need the model.
          {ai.checked_at && <> Checked {ago(ai.checked_at, now)} ago.</>}
        </>
      }
      actions={
        <>
          <Button size={size} icon={<RefreshIcon />} loading={check.isPending} onClick={() => check.mutate()}>
            Check again
          </Button>
          <LinkButton to="/settings" variant="ghost" size={size} icon={<SlidersIcon />}>
            AI settings
          </LinkButton>
          {/* Said once the check has come back and the endpoint still does not answer. */}
          <span role="status" className="visually-hidden">
            {check.isSuccess && check.data.reachable === false ? "Checked again: still offline." : ""}
          </span>
        </>
      }
    >
      <strong>The model endpoint does not answer{ai.detail ? `: ${ai.detail}` : ""}.</strong>
    </Callout>
  );
}
