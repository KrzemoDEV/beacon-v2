import { useState } from "react";
import { Outlet, useLocation, useSearchParams } from "react-router";
import { usePageTitle } from "../components/shell";
import { UnderlineTabs } from "../components/ui";
import { useIsMobile } from "../useIsMobile";

/** What the page gives the tab it shows: the slot beside the page tabs (the LLM tab's window choice). */
export type AuditOutletContext = { toolbar: HTMLElement | null };

/**
 * Audit: two tabs, each its own route so a link opens the right one. The sidebar's Audit item
 * and the breadcrumb match on the `/audit` prefix, so they stay active on both.
 *
 * On a phone an opened call (`?call=` on the LLM tab) is a page of its own, with a way back
 * instead of the tabs, and the top bar says "LLM call".
 */
export function AuditView() {
  const phone = useIsMobile();
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  // A ref callback kept in state: the tab renders into this element once it exists.
  const [toolbar, setToolbar] = useState<HTMLElement | null>(null);
  const onLlm = pathname.startsWith("/audit/llm");
  const callPage = phone && onLlm && params.has("call");
  usePageTitle(callPage ? "LLM call" : null);

  return (
    <section className="audit-page">
      {!callPage && (
        <div className="audit-tabs" data-phone={phone || undefined}>
          <UnderlineTabs
            label="Audit sections"
            current={onLlm ? "llm" : "log"}
            phone={phone}
            items={[
              { key: "log", to: "/audit", label: "Audit log" },
              { key: "llm", to: "/audit/llm", label: "LLM calls" },
            ]}
          />
          <div ref={setToolbar} className="audit-tabs-end" />
        </div>
      )}
      <Outlet context={{ toolbar } satisfies AuditOutletContext} />
    </section>
  );
}
