import { useRouteError } from "react-router";
import { PageError } from "./PageError";

/**
 * What the shell shows in a page's place when the page could not be loaded: most often its chunk
 * (the files of the panel are fetched when a page is first opened, and a new version replaces
 * them), or a page that threw. A reload fetches the current files, so it is the retry.
 */
export function PageLoadError() {
  const error = useRouteError();
  return (
    <>
      <h1 className="visually-hidden">Page could not load</h1>
      <PageError title="Could not load this page" error={error} onRetry={() => window.location.reload()}>
        The panel may have been updated since this tab was opened: Retry reloads it.
      </PageError>
    </>
  );
}
