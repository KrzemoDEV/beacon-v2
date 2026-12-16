import { createElement, use, type ComponentType } from "react";

// Every page made by `lazyPage`, so a test can load them all before it renders (`preloadPages`).
const pages = new Set<{ preload: () => Promise<unknown> }>();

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
  let loading: Promise<ComponentType<Props>> | undefined;

  const preload = () =>
    (loading ??= load().then(
      (component) => {
        loaded = component;
        return component;
      },
      (error: unknown) => {
        // Kept for now, so the render React retries at once meets the same error and reaches the
        // boundary (forgetting it here would start the import again, and again, for ever).
        // Forgotten a moment later, so the next time the page is drawn it asks again.
        setTimeout(() => (loading = undefined));
        throw error;
      },
    ));

  // `use` may be called conditionally: it suspends until the chunk has arrived.
  const LazyPage = (props: Props) => createElement(loaded ?? use(preload()), props);

  const page = Object.assign(LazyPage, { preload });
  pages.add(page);
  return page;
}

/** Load every page made so far: the test setup calls it so rendering a route is synchronous. */
export async function preloadPages(): Promise<void> {
  await Promise.all([...pages].map((page) => page.preload()));
}
