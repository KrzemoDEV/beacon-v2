import { useSearchParams } from "react-router";

/**
 * A choice kept in the address (`?status=error`): a filter that can be linked to and survives a
 * reload. A value that is not one of `allowed` (a stale or edited link) is the `fallback`; choosing
 * the fallback leaves the address clean. It replaces the history entry: filtering is not navigation.
 */
export function useUrlChoice<T extends string>(
  param: string,
  allowed: readonly T[],
  fallback: T,
): [T, (value: T) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get(param);
  const value = allowed.find((choice) => choice === raw) ?? fallback;

  function choose(next: T) {
    const updated = new URLSearchParams(params);
    if (next === fallback) updated.delete(param);
    else updated.set(param, next);
    setParams(updated, { replace: true });
  }
  return [value, choose];
}
