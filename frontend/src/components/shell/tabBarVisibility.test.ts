import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";
import { TOP_ZONE_PX, barVisibleAfterScroll, useHidingTabBar } from "./tabBarVisibility";

// A page 2000 px tall seen through an 800 px window: it ends at scrollY 1200.
const page = { viewportHeight: 800, pageHeight: 2000 };
const scroll = (y: number, previousY: number) => ({ y, previousY, ...page });

test("the bar is never hidden within 80 px of the top, however the page moves", () => {
  expect(barVisibleAfterScroll(false, scroll(TOP_ZONE_PX, 40))).toBe(true);
  expect(barVisibleAfterScroll(true, scroll(30, 10))).toBe(true);
  // The elastic overscroll of a phone reads as a negative position.
  expect(barVisibleAfterScroll(false, scroll(-12, 0))).toBe(true);
  expect(barVisibleAfterScroll(true, scroll(TOP_ZONE_PX + 1, TOP_ZONE_PX))).toBe(false);
});

test("scrolling down hides the bar and the first scroll up brings it back", () => {
  expect(barVisibleAfterScroll(true, scroll(400, 300))).toBe(false);
  expect(barVisibleAfterScroll(false, scroll(500, 400))).toBe(false);
  expect(barVisibleAfterScroll(false, scroll(499, 500))).toBe(true);
});

test("the bar is never hidden at the end of the page", () => {
  expect(barVisibleAfterScroll(true, scroll(1200, 1100))).toBe(true);
  expect(barVisibleAfterScroll(false, scroll(1199.5, 1100))).toBe(true);
  expect(barVisibleAfterScroll(true, scroll(1190, 1100))).toBe(false);
});

test("without movement the bar stays as it was", () => {
  expect(barVisibleAfterScroll(true, scroll(600, 600))).toBe(true);
  expect(barVisibleAfterScroll(false, scroll(600, 600))).toBe(false);
});

// The hook: jsdom does no layout, so the window's numbers are set by hand.
const original = { innerHeight: window.innerHeight };
function setPage(y: number) {
  Object.defineProperty(window, "scrollY", { configurable: true, value: y });
  window.dispatchEvent(new Event("scroll"));
}
afterEach(() => {
  Object.defineProperty(window, "scrollY", { configurable: true, value: 0 });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: original.innerHeight });
  vi.restoreAllMocks();
});

test("the hook follows the window: hidden on the way down, shown on the way up and after reveal", () => {
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
  vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(2000);
  Object.defineProperty(window, "scrollY", { configurable: true, value: 0 });
  const { result, rerender } = renderHook(({ path }) => useHidingTabBar(path, true), {
    initialProps: { path: "/sessions" },
  });
  expect(result.current.hidden).toBe(false);

  act(() => setPage(300));
  expect(result.current.hidden).toBe(true);
  act(() => setPage(250));
  expect(result.current.hidden).toBe(false);

  act(() => setPage(500));
  expect(result.current.hidden).toBe(true);
  act(() => result.current.reveal());
  expect(result.current.hidden).toBe(false);

  // A new page starts with the bar in reach.
  act(() => setPage(700));
  expect(result.current.hidden).toBe(true);
  rerender({ path: "/tasks" });
  expect(result.current.hidden).toBe(false);
});

test("the Tab key brings a hidden bar back, other keys do not", () => {
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
  vi.spyOn(document.documentElement, "scrollHeight", "get").mockReturnValue(2000);
  const { result } = renderHook(() => useHidingTabBar("/sessions", true));
  act(() => setPage(500));
  expect(result.current.hidden).toBe(true);

  act(() => void document.dispatchEvent(new KeyboardEvent("keydown", { key: "a" })));
  expect(result.current.hidden).toBe(true);
  act(() => void document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab" })));
  expect(result.current.hidden).toBe(false);
});

test("a disabled hook (a desktop) listens to nothing and never hides", () => {
  const add = vi.spyOn(window, "addEventListener");
  const addDocument = vi.spyOn(document, "addEventListener");
  const { result } = renderHook(() => useHidingTabBar("/sessions", false));
  expect(add.mock.calls.filter(([type]) => type === "scroll")).toHaveLength(0);
  expect(addDocument.mock.calls.filter(([type]) => type === "keydown")).toHaveLength(0);
  act(() => setPage(900));
  expect(result.current.hidden).toBe(false);
});
