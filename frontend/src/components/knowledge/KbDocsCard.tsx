import type { ReactNode } from "react";
import type { KbPage } from "../../api/kb";
import { useIsMobile } from "../../useIsMobile";
import { FileIcon } from "../icons";
import { ExternalIcon } from "../settings/icons";
import { EmptyState, LinkButton, StatusPill, type StatusTone } from "../ui";
import { Section } from "./Section";
import { DocRow } from "./DocRow";
import { GavelIcon } from "./icons";
import { safeKbHref } from "./kbWrites";

/** The status line of an ADR is free text in the page's front matter: the usual words get their hue. */
export function adrTone(status: string): StatusTone {
  switch (status.toLowerCase()) {
    case "accepted":
      return "done";
    case "proposed":
      return "waiting";
    case "rejected":
      return "error";
    default:
      // superseded, deprecated and anything else: no longer (or not yet) in force.
      return "idle";
  }
}

/**
 * A list of the KB's pages in the project's folder: the accepted decisions (ADRs, with their
 * status) or the canonical pages people write for agents to read. Each opens in the KB's own
 * viewer when the operator configured its address; without one the path alone is shown.
 */
export function KbDocsCard({
  kind,
  pages,
  browseUrl,
}: {
  kind: "adr" | "canonical";
  pages: KbPage[];
  browseUrl: string | null;
}) {
  const phone = useIsMobile();
  const adr = kind === "adr";
  const count = pages.length;
  return (
    <Section
      icon={adr ? <GavelIcon /> : <FileIcon />}
      title={adr ? "Accepted decisions" : "Canonical pages"}
      caption={
        adr
          ? `${count} ${count === 1 ? "ADR" : "ADRs"}${phone ? "" : " in the KB"}`
          : phone
            ? `${count} ${count === 1 ? "page" : "pages"}`
            : "Written by people, read by agents"
      }
    >
      {count === 0 ? (
        <EmptyState size="sm" title={adr ? "No accepted decisions yet" : "No canonical pages"}>
          {adr
            ? "Accept a decision in the ledger and Beacon writes its ADR page here."
            : "Pages in the project's canonical folder appear here for agents to read."}
        </EmptyState>
      ) : (
        <ul className="pk-list">
          {pages.map((page) => {
            const title = page.title || page.path;
            const href = safeKbHref(browseUrl, page.path);
            const status: ReactNode =
              adr && page.status ? <StatusPill size="sm" tone={adrTone(page.status)} label={page.status} /> : null;
            return (
              <DocRow
                key={page.path}
                icon={adr ? <GavelIcon /> : <FileIcon />}
                title={title}
                detail={page.title ? page.path : undefined}
                stack={phone}
                dim={adr && page.status?.toLowerCase() === "superseded"}
                status={status}
                end={
                  !adr && href ? (
                    <LinkButton
                      href={href}
                      variant="ghost"
                      size={phone ? "lg" : "sm"}
                      icon={<ExternalIcon />}
                      aria-label={`Open ${title} in the KB viewer`}
                    >
                      Open
                    </LinkButton>
                  ) : undefined
                }
              />
            );
          })}
        </ul>
      )}
    </Section>
  );
}
