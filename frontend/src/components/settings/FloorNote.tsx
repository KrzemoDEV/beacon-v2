import { LockIcon } from "../icons";

/**
 * Why Auto is locked for the actions that reach into a session (ADR-037). Written once: on a
 * desktop it sits under the group's header and the locked Auto points at it
 * (`aria-describedby`); on a phone it is the top of the sheet a tap on the lock opens.
 */
export function FloorNote({ id }: { id?: string }) {
  return (
    <p id={id} className="settings-floor">
      <span className="settings-floor-icon">
        <LockIcon />
      </span>
      <span>
        <strong>Auto is locked for these.</strong> They answer a permission, type into a running session, or start
        and stop one, so they always wait for your click (ADR-037, per-action execution policy). Lifting that needs a
        new decision record, not a setting.
      </span>
    </p>
  );
}
