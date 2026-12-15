import { useRef, useState } from "react";
import { EyeIcon } from "../../components/knowledge/icons";
import { Button, Card } from "../../components/ui";
import { useKnowledgeInventory, useProjectKnowledge } from "../../kb";
import { useProject } from "../../queries";
import { useIsMobile } from "../../useIsMobile";
import { useExplorerParams } from "./knowledge/Explorer";
import { InventoryTiles } from "./knowledge/InventoryTiles";
import { MemoryBrowser } from "./knowledge/MemoryBrowser";
import { PagesBrowser } from "./knowledge/PagesBrowser";
import { PromptModal } from "./knowledge/PromptModal";

/**
 * What Beacon keeps for the project: counts of everything on top, then an explorer over the retrieval
 * memory the chat searches and the shared KB pages (the text a hosted model may be given). The
 * prompt a delegate would get for a task opens in a full-screen modal; its button is in the
 * explorer's header on a desktop and under the list on a phone, and it gets the focus back.
 */
export function KnowledgeTab({ slug }: { slug: string }) {
  const phone = useIsMobile();
  const { browse, item } = useExplorerParams();
  const [promptOpen, setPromptOpen] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const name = useProject(slug).data?.name ?? slug;
  const inventory = useKnowledgeInventory(slug).data;
  const pages = useProjectKnowledge(slug).data;

  const counts = {
    memory: inventory?.memory.reduce((a, row) => a + row.total, 0),
    pages: pages?.shared_total,
  };
  const previewButton = (
    <Button
      ref={opener}
      size={phone ? "lg" : "md"}
      icon={<EyeIcon />}
      aria-haspopup="dialog"
      onClick={() => setPromptOpen(true)}
    >
      Preview a prompt
    </Button>
  );
  // A phone shows an open chunk as a page of its own: nothing else of the tab around it.
  const itemOpen = phone && item !== null;
  return (
    <div className="pk-knowledge">
      {!itemOpen && <InventoryTiles slug={slug} />}
      {browse === "memory" ? (
        <MemoryBrowser slug={slug} name={name} counts={counts} preview={previewButton} />
      ) : (
        <PagesBrowser slug={slug} name={name} counts={counts} preview={previewButton} />
      )}
      {phone && !itemOpen && (
        <Card className="pk-promo">
          <p>See what an agent would get for a task</p>
          {previewButton}
        </Card>
      )}
      {promptOpen && (
        <PromptModal
          slug={slug}
          name={name}
          onClose={() => {
            setPromptOpen(false);
            opener.current?.focus();
          }}
        />
      )}
    </div>
  );
}
