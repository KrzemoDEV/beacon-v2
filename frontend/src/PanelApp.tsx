import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { createBrowserRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { panelRoutes } from "./routes";

/**
 * The panel itself: its router, its pages and the shell. Its own chunk, loaded by `App` once the
 * login is known to be good, so the login and gate screens do not download any of it. Created once
 * per login; the routes are shared with the tests.
 */
export function PanelApp({ queryClient, onLoggedOut }: { queryClient: QueryClient; onLoggedOut: () => void }) {
  const [router] = useState(() => createBrowserRouter(panelRoutes(onLoggedOut)));
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
