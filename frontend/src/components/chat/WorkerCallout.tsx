import { useHealth } from "../../queries";
import { workerLine } from "../../systemStatus";
import { useNow } from "../../tasks";
import { PulseIcon } from "../icons";
import { Callout } from "../ui";

/** Under a queued turn: the worker that would start it is gone. Nothing while it is there, or not known. */
export function WorkerCallout() {
  const now = useNow(30_000);
  const { tone, text } = workerLine(useHealth(), now);
  if (tone !== "warn" && tone !== "bad") return null;
  return (
    <Callout
      tone="waiting"
      title={tone === "warn" ? `The worker was last seen ${text}` : `The worker was ${text}`}
      icon={<PulseIcon />}
    >
      Answers start once it is back.
    </Callout>
  );
}
