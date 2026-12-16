import { act, render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { createMemoryRouter, Outlet } from "react-router";
import { RouterProvider } from "react-router/dom";
import { lazyPage } from "../../lazyPage";
import { PageLoadError } from "./PageLoadError";

test("a page whose chunk cannot be loaded fails in its place, and the shell around it stays", async () => {
  vi.spyOn(console, "error").mockImplementation(() => undefined); // React logs what the router catches
  const Gone = lazyPage<object>(() => Promise.reject(new TypeError("Failed to fetch dynamically imported module")));
  const router = createMemoryRouter(
    [
      {
        element: (
          <>
            <nav aria-label="Main">the shell</nav>
            <Suspense fallback={<p>loading the page</p>}>
              <Outlet />
            </Suspense>
          </>
        ),
        children: [{ errorElement: <PageLoadError />, children: [{ path: "/", element: <Gone /> }] }],
      },
    ],
    { initialEntries: ["/"] },
  );

  await act(async () => {
    render(<RouterProvider router={router} />);
  });

  expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this page");
  expect(screen.getByText(/Failed to fetch dynamically imported module/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "Main" })).toBeInTheDocument();
  vi.restoreAllMocks();
});
