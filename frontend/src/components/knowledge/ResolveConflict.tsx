import { useId } from "react";
import type { KbWrite } from "../../api/kb";
import { ago } from "../../sessions";
import { useIsMobile } from "../../useIsMobile";
import { ChevronDownIcon } from "../icons";
import { Button, ResponsiveOverlay } from "../ui";

/**
 * "Resolve…" on a page in conflict: a neutral button that opens a Popover (a sheet on a phone) with
 * what happened and the two ways out. Overwrite replaces someone's edit and cannot be undone, so
 * it is the destructive button here and says what it costs; Detach hands the page to its editor
 * and can be undone with Resume. Neither is yellow: this row has no "recommended" answer.
 */
export function ResolveConflict({
  write,
  writable,
  pending,
  error,
  onResolve,
  now = Date.now(),
}: {
  write: KbWrite;
  /** KB writes are on: Overwrite needs them, Detach does not. */
  writable: boolean;
  pending: boolean;
  error: string | null;
  onResolve: (action: "overwrite" | "detach") => void;
  now?: number;
}) {
  const phone = useIsMobile();
  const base = useId();
  const size = phone ? "lg" : "md";
  const who = write.conflict_reason === "deleted" ? "deleted" : "edited";
  const page = write.path.split("/").slice(-2).join("/");
  return (
    <ResponsiveOverlay
      title="Resolve the conflict"
      hint="Esc closes"
      width={400}
      trigger={(props) => (
        <Button {...props} size={size} icon={<ChevronDownIcon />} aria-label={`Resolve ${write.path}…`}>
          Resolve…
        </Button>
      )}
    >
      {({ close }) => (
        <div className="pk-resolve">
          <p className="pk-resolve-text">
            Someone {who} <code className="pk-path-inline">{page}</code> in the KB
            {write.edited_at && (
              <>
                {" "}
                <b>{ago(write.edited_at, now)} ago</b>
              </>
            )}
            {write.written_at && (
              <>
                , after Beacon wrote it <b>{ago(write.written_at, now)} ago</b>
              </>
            )}
            . Beacon stopped writing it until you choose.
          </p>
          <div className="pk-resolve-choice">
            <Button
              variant="destructive"
              size={size}
              loading={pending}
              aria-disabled={!writable || undefined}
              aria-describedby={`${base}-overwrite`}
              onClick={() => onResolve("overwrite")}
            >
              Overwrite
            </Button>
            <p id={`${base}-overwrite`}>
              {writable
                ? `Replaces their ${who === "deleted" ? "deletion" : "edit"} with Beacon's version.`
                : "KB writes are off (BEACON_KB_WRITE_URL is not set), so Beacon cannot write its version."}
            </p>
          </div>
          <div className="pk-resolve-choice">
            <Button size={size} disabled={pending} aria-describedby={`${base}-detach`} onClick={() => onResolve("detach")}>
              Detach
            </Button>
            <p id={`${base}-detach`}>Leaves the page to its editor; Beacon stops writing it.</p>
          </div>
          {error && (
            <p role="alert" className="pk-error">
              {error}
            </p>
          )}
          <Button variant="ghost" size={size} block onClick={close}>
            Cancel
          </Button>
        </div>
      )}
    </ResponsiveOverlay>
  );
}
