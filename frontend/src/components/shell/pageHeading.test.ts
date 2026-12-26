import { pageHeading, panelHandle } from "./pageHeading";

test("a page in the navigation shows its group over its name", () => {
  expect(pageHeading("/machines", [])).toEqual({
    kicker: "Monitor",
    title: "Machines",
    phoneTitle: "Machines",
    ownsHeading: false,
    focusTitle: false,
    focusKey: "machines",
    current: "/machines",
  });
  // A page below a section belongs to it.
  expect(pageHeading("/settings/actions", [])).toMatchObject({ kicker: "System", title: "Settings" });
  expect(pageHeading("/pulls/p7", [])).toMatchObject({ kicker: "Monitor", title: "Pull requests" });
});

test("a page that draws its own h1 says so, and the kicker names the section it is in", () => {
  expect(pageHeading("/sessions/s1", [{ ownsHeading: true, title: "Session" }])).toEqual({
    kicker: "Monitor · Sessions",
    title: "Session",
    phoneTitle: "Session",
    ownsHeading: true,
    focusTitle: false,
    // Every session is its own page for focus; the list and its tabs are one.
    focusKey: "/sessions/s1",
    current: "/sessions",
  });
});

test("a path outside the navigation is Beacon's, titled by its route, and lights no page", () => {
  const handle = { title: "Page not found", shortTitle: "Not found", outsideNav: true, focusTitle: true };
  expect(pageHeading("/nope", [handle])).toEqual({
    kicker: "Beacon",
    title: "Page not found",
    phoneTitle: "Not found",
    ownsHeading: false,
    focusTitle: true,
    focusKey: "nope",
    current: null,
  });
  // Even when the path starts like a page of the navigation.
  expect(pageHeading("/settings/tokens", [handle])).toMatchObject({ kicker: "Beacon", current: null });
});

test("pages of one section share a focus key, so a tab inside a page does not move focus", () => {
  expect(pageHeading("/audit", []).focusKey).toBe(pageHeading("/audit/llm", []).focusKey);
  expect(pageHeading("/audit", []).focusKey).not.toBe(pageHeading("/tasks", []).focusKey);
});

test("a route handle that is not an object is no handle", () => {
  expect(panelHandle(undefined)).toEqual({});
  expect(panelHandle(null)).toEqual({});
  expect(panelHandle({ ownsHeading: true })).toEqual({ ownsHeading: true });
});
