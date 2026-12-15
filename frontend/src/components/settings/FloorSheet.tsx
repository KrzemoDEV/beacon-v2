import type { ActionPolicy } from "../../api/chat";
import { BottomSheet, Button, FactList, FactRow } from "../ui";
import { FloorNote } from "./FloorNote";
import { policyLabel } from "./policy";

/**
 * The phone's answer to a tap on a locked Auto: the floor sentence, what this action is set to
 * and may be set to, and what Confirm and Deny each do. A desktop reads the same sentence inline.
 */
export function FloorSheet({ row, onClose }: { row: ActionPolicy; onClose: () => void }) {
  return (
    <BottomSheet
      open
      onClose={onClose}
      title="Why Auto is locked"
      footer={
        <Button size="lg" block onClick={onClose}>
          Got it
        </Button>
      }
    >
      <div className="settings-sheet">
        <FloorNote />
        <FactList>
          <FactRow label="Action" value={row.action} mono />
          <FactRow label="Policy" value={`${policyLabel(row.policy)}${row.is_default ? " (default)" : ""}`} />
          <FactRow label="Allowed" value={row.allowed.map(policyLabel).join(", ")} />
        </FactList>
        <p className="settings-sheet-text">
          Under <strong>Confirm</strong> the chat shows the request as a card with Approve; under <strong>Deny</strong>{" "}
          the model is told it may not.
        </p>
      </div>
    </BottomSheet>
  );
}
