import type { UseQueryResult } from "@tanstack/react-query";
import type { SessionSummary } from "../../api/client";
import type { SessionFilter } from "../../api/sessions";
import { listName } from "../../sessions";
import { PageError } from "../shell/PageError";

/**
 * A list the server filters (a status tab, a machine) that could not be read. The page's own
 * newest-sessions list must not pass for it: this says so, and Retry reads it again. When an
 * earlier read is still shown it is "may be old" (amber), else the list is simply not there.
 * `partial` is true when the page shows its own partial list under the error.
 */
export function FilteredListError({
  filter,
  remote,
  partial,
}: {
  filter: SessionFilter;
  remote: UseQueryResult<SessionSummary[]>;
  partial: boolean;
}) {
  return (
    <PageError
      title={`Could not load the ${listName(filter)}`}
      error={remote.error}
      onRetry={() => void remote.refetch()}
      tone={remote.data ? "waiting" : "error"}
    >
      {remote.data ? "What is shown may be old." : partial ? "Below are only the newest sessions Beacon holds." : undefined}
    </PageError>
  );
}
