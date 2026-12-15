import { useSearchParams } from "react-router";

// The shape of a machine name (the backend's `MACHINE_NAME`): anything else in the address is not a
// machine and is ignored, as `useUrlChoice` ignores a status it does not know.
const MACHINE_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/;

/**
 * The machine the board is filtered to, kept in the address (`?machine=studio`) so the filter can be
 * linked to (a machine card does) and survives a reload; and the way to remove it. Removing it
 * keeps the other choices in the address (the status tab) and replaces the history entry: filtering
 * is not navigation.
 */
export function useMachineFilter(): [string | null, () => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get("machine");
  const machine = raw !== null && MACHINE_NAME.test(raw) ? raw : null;

  function clear() {
    const updated = new URLSearchParams(params);
    updated.delete("machine");
    setParams(updated, { replace: true });
  }
  return [machine, clear];
}
