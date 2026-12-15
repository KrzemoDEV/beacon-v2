import { useState } from "react";

/**
 * True when `active` turned on while the page was open, false when it was already on at the first
 * answer (or is off). A failure that shows up in front of the person is announced; one that was
 * there when the page opened is only read in order. `undefined` means "not known yet".
 *
 * It adjusts state while rendering ("storing information from previous renders", React docs)
 * instead of in an effect, so the announcement is in the same render as the failure.
 */
export function useAppeared(active: boolean | undefined): boolean {
  const [seen, setSeen] = useState<boolean | undefined>(undefined);
  const [appeared, setAppeared] = useState(false);
  if (active !== undefined && active !== seen) {
    setSeen(active);
    setAppeared(active && seen === false);
  }
  return appeared;
}
