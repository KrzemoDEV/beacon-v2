import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import { createBrowserRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { api, ApiError, retryRead } from "./api/client";
import { CheckingGate, NotConfiguredGate, UnreachableGate } from "./components/shell/GateScreen";
import { panelRoutes } from "./routes";
import { LoginView } from "./views/LoginView";
import "./styles.css";

/**
 * Where the app is before and after login. `unreachable` remembers how many tries failed in a
 * row and when the last one did: the gate retries by itself, slower each time.
 */
type Screen =
  | { kind: "checking" }
  | { kind: "unconfigured" }
  | { kind: "login" }
  | { kind: "panel" }
  | { kind: "unreachable"; error: unknown; failures: number; failedAt: number };

/**
 * The server's version for the gate cards. /api/health answers without a login, so it can be read
 * before one. A failure is ignored (the card just has no version), and the last version read is
 * kept, so the unreachable screen can still show it.
 */
function useServerVersion(): string | undefined {
  const [version, setVersion] = useState<string>();
  useEffect(() => {
    api
      .health()
      .then((health) => setVersion(health.version))
      .catch(() => undefined);
  }, []);
  return version;
}

export function App() {
  const [screen, setScreen] = useState<Screen>({ kind: "checking" });
  const version = useServerVersion();

  // One client for the whole app. A 401 from any query or mutation means the
  // login expired, so every request ends up at the same place: the login screen.
  const [queryClient] = useState(() => {
    const onError = (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) setScreen({ kind: "login" });
    };
    return new QueryClient({
      queryCache: new QueryCache({ onError }),
      mutationCache: new MutationCache({ onError }),
      defaultOptions: {
        // Reads retry a network blip or a timeout; an error answer is final (see retryRead).
        queries: { retry: retryRead },
      },
    });
  });

  /**
   * Ask the server who is calling. It also is the retry of the unreachable screen and the Check
   * again of the not-configured one, so it does not go back to "checking": the screen that is
   * showing stays until the answer says otherwise.
   */
  const check = useCallback(async () => {
    try {
      const state = await api.me();
      if (!state.configured) setScreen({ kind: "unconfigured" });
      else setScreen({ kind: state.authenticated ? "panel" : "login" });
    } catch (error) {
      setScreen((current) => ({
        kind: "unreachable",
        error,
        failures: current.kind === "unreachable" ? current.failures + 1 : 1,
        failedAt: Date.now(),
      }));
    }
  }, []);

  useEffect(() => {
    void check();
  }, [check]);
  const loggedOut = useCallback(() => setScreen({ kind: "login" }), []);
  // Nothing cached under the old login may show after the next one.
  useEffect(() => {
    if (screen.kind === "login") queryClient.clear();
  }, [screen.kind, queryClient]);

  switch (screen.kind) {
    case "checking":
      return <CheckingGate />;
    case "unconfigured":
      return <NotConfiguredGate onCheckAgain={check} version={version} />;
    case "login":
      return <LoginView onLoggedIn={() => void check()} version={version} />;
    case "unreachable":
      return (
        <UnreachableGate
          error={screen.error}
          failures={screen.failures}
          failedAt={screen.failedAt}
          onRetry={check}
          version={version}
        />
      );
    case "panel":
      return <Panel queryClient={queryClient} onLoggedOut={loggedOut} />;
  }
}

function Panel({ queryClient, onLoggedOut }: { queryClient: QueryClient; onLoggedOut: () => void }) {
  // Created once per login; the routes are shared with the tests.
  const [router] = useState(() => createBrowserRouter(panelRoutes(onLoggedOut)));
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
