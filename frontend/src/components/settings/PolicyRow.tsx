import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { type ActionPolicy, chatApi, type Policy } from "../../api/chat";
import { policiesKey } from "../../chat";
import { ago } from "../../sessions";
import { FloorSheet } from "./FloorSheet";
import { PolicySeg } from "./PolicySeg";

/** "default", or who changed it last and when. Changing a policy is human only, so it was you. */
function metaLine(row: ActionPolicy): string | null {
  if (row.is_default) return "default";
  return row.updated_at ? `changed ${ago(row.updated_at)} ago by you` : null;
}

/**
 * One chat action on Settings -> Actions: its name, what it does, the meta line and the
 * `PolicySeg`. Saving is the row's own: the chosen policy shows at once, the control is busy
 * with a spinner until the server has answered, and a refusal is written under the row.
 *
 * On a phone (`phone`) the control sits under the text at full width, and a tap on the locked
 * Auto opens the sheet that explains the floor. On a desktop the group's inline note does
 * (`floorNoteId` is its id).
 */
export function PolicyRow({ row, phone, floorNoteId }: { row: ActionPolicy; phone: boolean; floorNoteId?: string }) {
  const queryClient = useQueryClient();
  const [explaining, setExplaining] = useState(false);
  const change = useMutation({
    mutationFn: (policy: Policy) => chatApi.setPolicy(row.action, policy),
    onSettled: () => queryClient.invalidateQueries({ queryKey: policiesKey }),
  });
  const meta = metaLine(row);

  return (
    <li className="settings-row" data-layout={phone ? "phone" : "desktop"}>
      <div className="settings-row-text">
        <code className="settings-row-action">{row.action}</code>
        <span className="settings-row-description">{row.description}</span>
        {meta && <span className="settings-row-meta">{meta}</span>}
      </div>
      <div className="settings-row-control">
        <PolicySeg
          action={row.action}
          // The choice shows at once; a refusal puts the old one back when the row is read again.
          value={change.isPending ? change.variables : row.policy}
          allowed={row.allowed}
          onChange={change.mutate}
          onLockedPress={phone ? () => setExplaining(true) : undefined}
          describedBy={phone ? undefined : floorNoteId}
          disabled={change.isPending}
          size={phone ? "lg" : "md"}
        />
        {change.isPending && <span className="ui-spinner settings-row-spinner" aria-hidden="true" />}
        <span className="visually-hidden" role="status">
          {change.isPending ? `Saving the policy of ${row.action}` : ""}
        </span>
      </div>
      {change.error && (
        <p role="alert" className="settings-row-error">
          {change.error.message}
        </p>
      )}
      {explaining && <FloorSheet row={row} onClose={() => setExplaining(false)} />}
    </li>
  );
}
