import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { RETRY_MAX_MS, retryDelayMs, useAutoRetry } from "./autoRetry";

test("the wait doubles from 2 s and stops growing at 30 s", () => {
  expect([1, 2, 3, 4, 5, 6, 7].map(retryDelayMs)).toEqual([
    2_000, 4_000, 8_000, 16_000, 30_000, 30_000, 30_000,
  ]);
  expect(retryDelayMs(60)).toBe(RETRY_MAX_MS);
  // Nothing has failed yet (or a bad count): the first wait.
  expect(retryDelayMs(0)).toBe(2_000);
});

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

test("the hook retries once the wait has passed and counts down in whole seconds", () => {
  const retry = vi.fn();
  const failedAt = Date.now();
  const { result } = renderHook(() => useAutoRetry(2, failedAt, retry));
  // Second failure in a row: 4 s.
  expect(result.current).toEqual({ secondsLeft: 4, secondsSince: 0 });

  act(() => vi.advanceTimersByTime(3_000));
  expect(retry).not.toHaveBeenCalled();
  expect(result.current).toEqual({ secondsLeft: 1, secondsSince: 3 });

  act(() => vi.advanceTimersByTime(1_000));
  expect(retry).toHaveBeenCalledTimes(1);
  expect(result.current.secondsLeft).toBe(0);
});

test("leaving the screen cancels the pending retry and the clock", () => {
  const retry = vi.fn();
  const { unmount } = renderHook(() => useAutoRetry(1, Date.now(), retry));
  expect(vi.getTimerCount()).toBeGreaterThan(0);
  unmount();
  expect(vi.getTimerCount()).toBe(0);
  vi.advanceTimersByTime(60_000);
  expect(retry).not.toHaveBeenCalled();
});

test("a new failure starts the next, longer wait", () => {
  const retry = vi.fn();
  const { rerender } = renderHook(({ failures, failedAt }) => useAutoRetry(failures, failedAt, retry), {
    initialProps: { failures: 1, failedAt: Date.now() },
  });
  act(() => vi.advanceTimersByTime(2_000));
  expect(retry).toHaveBeenCalledTimes(1);

  rerender({ failures: 2, failedAt: Date.now() });
  act(() => vi.advanceTimersByTime(3_999));
  expect(retry).toHaveBeenCalledTimes(1);
  act(() => vi.advanceTimersByTime(1));
  expect(retry).toHaveBeenCalledTimes(2);
});
