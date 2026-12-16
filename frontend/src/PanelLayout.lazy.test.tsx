import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, within } from "@testing-library/react";
import { createMemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { beforeEach, vi } from "vitest";
import { lazyPage } from "./lazyPage";
import { PanelLayout } from "./PanelLayout";
import { FakeEventSource, json, routeFetch } from "./test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

test("a page that is still being downloaded shows the page skeleton inside the shell, then the page", async () => {
  routeFetch({ "GET /api/sessions": () => json(200, []) });
  let arrive: () => void = () => {};
  const Heavy = lazyPage(
    () => new Promise<() => React.JSX.Element>((resolve) => (arrive = () => resolve(() => <h1>The heavy page</h1>))),
  );
  const router = createMemoryRouter(
    [{ element: <PanelLayout onLoggedOut={() => undefined} />, children: [{ path: "/heavy", element: <Heavy /> }] }],
    { initialEntries: ["/heavy"] },
  );

  await act(async () => {
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
  });

  // The sidebar is there at once; the page's place holds a busy skeleton, named for a screen reader.
  expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  expect(within(screen.getByRole("main")).getByText("Loading the page")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "The heavy page" })).not.toBeInTheDocument();

  await act(async () => {
    arrive();
    await new Promise((resolve) => setTimeout(resolve, 0));
  });

  expect(screen.getByRole("heading", { name: "The heavy page" })).toBeInTheDocument();
  expect(screen.queryByText("Loading the page")).not.toBeInTheDocument();
});
