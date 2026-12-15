import { useMemo } from "react";
import { parseMarkdown } from "../../eventText";
import { adrName } from "../../reviewQueue";
import { Markdown } from "../Markdown";
import { failureSentence } from "../shell/failure";
import { Skeleton } from "../ui";
import { useAdrPreview } from "./useAdrPreview";

/**
 * What accepting would write: the page's path and its text, read from the server when the preview
 * opens. The page text comes from an agent's proposal, so it is rendered by `Markdown` (text,
 * bold, code, lists, tables) and nothing else.
 */
export function AdrPreview({ project, seq }: { project: string; seq: number }) {
  const query = useAdrPreview(project, seq);
  const page = query.data;
  const blocks = useMemo(() => (page ? parseMarkdown(page.markdown, { headings: true }) : []), [page]);

  if (query.isPending) return <Skeleton kind="row" label="Loading the ADR page" />;
  if (query.error) {
    return (
      <p role="alert" className="rq-error">
        {failureSentence(query.error)}
      </p>
    );
  }
  if (!page) return null;
  return (
    <div className="rq-adr">
      <p className="rq-kicker">Accepting writes</p>
      <p className="rq-adr-path">{page.path}</p>
      <p className="rq-adr-note">
        The number is taken when the page is written.
        {page.template_path && (
          <>
            {" "}
            Template <code>{page.template_path}</code>
          </>
        )}
        {page.supersedes_kb_ref && <>; the page names {adrName(page.supersedes_kb_ref)} as superseded</>}.
      </p>
      <div className="rq-adr-page">
        <Markdown blocks={blocks} />
      </div>
    </div>
  );
}
