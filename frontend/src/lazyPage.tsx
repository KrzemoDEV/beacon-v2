import { createElement, use, useLayoutEffect, type ComponentType } from "react";

// Every page made by `lazyPage`, so a test can load them all before it renders (`preloadPages`).
const pages = new Set<{ preload: () => Promise<unknown> }>();

/** One load of a page's chunk. */
type Attempt<Props> = {
  promise: Promise<ComponentType<Props>>;
  /** Set when the load failed, with what it failed with. */
  failure?: { error: unknown };
  /** Forget this attempt, so the next draw loads the chunk again. */
  forget: () => void;
};

/**
 * Drawn in place of a page whose chunk failed to load. Once it is on screen it hands the error to
 * the nearest error boundary and forgets the failure, so the next draw of the page asks again.
 * Forgotten in a microtask: while React hands the error over it may call the page once more, at once
 * (in development, to describe the component stack), and that call must still meet the failure.
 */
function FailedPage({ error, forget }: { error: unknown; forget: () => void }) {
  useLayoutEffect(() => {
    queueMicrotask(forget);
    throw error;
  }, [error, forget]);
  return null;
}

/**
 * A component that is loaded the first time it is drawn: `load` is a dynamic `import()` the build
 * turns into a chunk of its own, so what a visitor does not open is not downloaded (the login
 * screen needs none of the panel). Draw it inside a `<Suspense fallback>`: until the chunk is
 * there, that is shown.
 *
 * It is `React.lazy` with one difference: once loaded, it draws on the very next render with no
 * suspending, so a test that loads its pages first (`preloadPages`) sees them at once, as if they
 * were not split. A chunk that fails to load (a network drop, or a new deploy that removed the old
 * files) is tried again the next time the page is drawn; the error goes to the nearest error
 * boundary meanwhile.
 */
export function lazyPage<Props extends object>(load: () => Promise<ComponentType<Props>>) {
  let loaded: ComponentType<Props> | undefined;
  // The load under way, or the last one, which failed and is not on screen yet.
  let attempt: Attempt<Props> | undefined;

  const begin = () => {
    const next: Attempt<Props> = {
      forget: () => {
        if (attempt === next) attempt = undefined;
      },
      promise: load().then(
        (component) => {
          loaded = component;
          return component;
        },
        (error: unknown) => {
          next.failure = { error };
          throw error;
        },
      ),
    };
    attempt = next;
    return next;
  };

  const preload = () => (attempt === undefined || attempt.failure ? begin() : attempt).promise;

  const LazyPage = (props: Props) => {
    if (loaded) return createElement(loaded, props);
    const current = attempt ?? begin();
    // A failure is kept until it is on screen. React draws the page more than once after the load
    // failed (once the promise has settled, again to recover from the error, again for the Suspense
    // boundary), not always with the same props object; each of those draws must meet the failure,
    // or the page would load again behind the error boundary's back. Forgotten when `FailedPage`
    // commits, so the next time the page is drawn it asks for the chunk again. A timer would race
    // React's own scheduling of those draws.
    if (current.failure) return createElement(FailedPage, { error: current.failure.error, forget: current.forget });
    // `use` may be called conditionally: it suspends until the chunk has arrived.
    return createElement(use(current.promise), props);
  };

  const page = Object.assign(LazyPage, { preload });
  pages.add(page);
  return page;
}

/** Load every page made so far: the test setup calls it so rendering a route is synchronous. */
export async function preloadPages(): Promise<void> {
  await Promise.all([...pages].map((page) => page.preload()));
}
