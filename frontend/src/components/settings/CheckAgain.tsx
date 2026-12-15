import { ago } from "../../sessions";
import { RefreshIcon } from "../icons";
import { Button } from "../ui";

/**
 * "Check again" for an integration that is probed on demand (the AI endpoint, Phoenix): asks the
 * server to probe now instead of answering from its cache. While it runs the button is busy and a
 * status line says so; "Checked 12 s ago" says how old the shown answer is; a failed request is
 * written next to it.
 */
export function CheckAgain({
  onCheck,
  pending,
  error,
  checkedAt,
  phone,
  subject,
}: {
  onCheck: () => void;
  pending: boolean;
  error: Error | null;
  checkedAt: string | null | undefined;
  phone: boolean;
  /** What is checked, for the status line: "the AI endpoint". */
  subject: string;
}) {
  return (
    <>
      <Button variant="ghost" size={phone ? "lg" : "sm"} icon={<RefreshIcon />} loading={pending} onClick={onCheck}>
        Check again
      </Button>
      <span className="visually-hidden" role="status">
        {pending ? `Checking ${subject}` : ""}
      </span>
      {error && (
        <span role="alert" className="settings-card-note" data-tone="error">
          Could not check: {error.message}
        </span>
      )}
      {checkedAt && !error && <span className="settings-card-note">Checked {ago(checkedAt)} ago</span>}
    </>
  );
}
