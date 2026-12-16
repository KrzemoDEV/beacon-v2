import { act, render, screen } from "@testing-library/react";
import { Component, Suspense, type ReactNode } from "react";
import { lazyPage, preloadPages } from "./lazyPage";

/** Catches what a page throws, as the router's error element does. */
class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? <p>could not load</p> : this.props.children;
  }
}

const Hello = ({ name }: { name: string }) => <p>Hello {name}</p>;

/** Let what is waiting on a promise (the suspended page) run, inside act. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

test("shows the fallback until the chunk is there, then the page with its props", async () => {
  let arrive: () => void = () => {};
  const Page = lazyPage(() => new Promise<typeof Hello>((resolve) => (arrive = () => resolve(Hello))));
  // Rendered inside an async act, which is how a test lets a suspended page be retried.
  await act(async () => {
    render(
      <Suspense fallback={<p>loading the page</p>}>
        <Page name="Ada" />
      </Suspense>,
    );
  });
  expect(screen.getByText("loading the page")).toBeInTheDocument();

  await act(async () => {
    arrive();
    await settle();
  });

  expect(screen.getByText("Hello Ada")).toBeInTheDocument();
  expect(screen.queryByText("loading the page")).not.toBeInTheDocument();
});

test("a page that is loaded draws at once the next time, with no fallback", async () => {
  const Page = lazyPage(() => Promise.resolve(Hello));
  await Page.preload();

  render(
    <Suspense fallback={<p>loading the page</p>}>
      <Page name="Ada" />
    </Suspense>,
  );

  expect(screen.getByText("Hello Ada")).toBeInTheDocument();
});

test("preloadPages loads every page made, so a route renders without suspending", async () => {
  const Page = lazyPage(() => Promise.resolve(Hello));
  await preloadPages();

  render(
    <Suspense fallback={<p>loading the page</p>}>
      <Page name="Grace" />
    </Suspense>,
  );

  expect(screen.getByText("Hello Grace")).toBeInTheDocument();
});

test("a chunk that failed to load is asked for again the next time, not remembered as failed", async () => {
  let attempts = 0;
  const Page = lazyPage(() => {
    attempts += 1;
    return attempts === 1 ? Promise.reject(new Error("Failed to fetch dynamically imported module")) : Promise.resolve(Hello);
  });
  vi.spyOn(console, "error").mockImplementation(() => undefined); // React logs the error the boundary catches

  let first: ReturnType<typeof render> | undefined;
  await act(async () => {
    first = render(
      <Boundary>
        <Suspense fallback={<p>loading the page</p>}>
          <Page name="Ada" />
        </Suspense>
      </Boundary>,
    );
  });
  expect(await screen.findByText("could not load")).toBeInTheDocument();
  first?.unmount();
  await new Promise((resolve) => setTimeout(resolve, 20)); // the failure is forgotten a moment after it happened

  await act(async () => {
    render(
      <Suspense fallback={<p>loading the page</p>}>
        <Page name="Ada" />
      </Suspense>,
    );
  });
  expect(await screen.findByText("Hello Ada")).toBeInTheDocument();
  expect(attempts).toBe(2);
  vi.restoreAllMocks();
});
