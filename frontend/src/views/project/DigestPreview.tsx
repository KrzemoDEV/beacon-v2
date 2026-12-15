import { Link, useSearchParams } from "react-router";
import type { DigestPreview as Preview } from "../../api/ledger";
import { ListIcon, RefreshIcon } from "../../components/icons";
import { BookIcon } from "../../components/settings/icons";
import { CopyText } from "../../components/knowledge/CopyText";
import { DigestBody } from "../../components/knowledge/DigestView";
import { KbWriteRow } from "../../components/knowledge/KbWriteRow";
import { approxTokens } from "../../components/knowledge/digest";
import { PageError } from "../../components/shell";
import { Section } from "../../components/knowledge/Section";
import {
  Button,
  Callout,
  FactList,
  FactRow,
  Select,
  SegmentedTabs,
  Skeleton,
  formatCount,
  type SelectItem,
} from "../../components/ui";
import { useProjectKb } from "../../kb";
import { useDigestPreview } from "../../ledger";
import { useIsMobile } from "../../useIsMobile";

// The server's budget bounds (backend/src/beacon/ledger/digest.py) and the CLI's default.
const MIN_BUDGET = 500;
const MAX_BUDGET = 10_000;
const DEFAULT_BUDGET = 6000;
const BUDGETS = [MIN_BUDGET, 2000, 5000, DEFAULT_BUDGET, 8000, MAX_BUDGET];

const VIEWS = [
  { value: "rendered", label: "Rendered" },
  { value: "text", label: "Verbatim" },
] as const;
type View = (typeof VIEWS)[number]["value"];

const BUDGET_ITEMS: SelectItem[] = BUDGETS.map((budget) => ({
  value: String(budget),
  label: `${formatCount(budget)} characters`,
}));

/** The budget in the address: a number the server accepts, else the default. */
function budgetOf(raw: string | null): number {
  const value = Number(raw);
  return Number.isInteger(value) && value >= MIN_BUDGET && value <= MAX_BUDGET ? value : DEFAULT_BUDGET;
}

// What a section is called in the "What goes in" card; its full title is on the digest itself.
const SECTION_LABEL: Record<Preview["sections"][number]["key"], string> = {
  current: "Current",
  open: "Open",
  new: "New",
};

function shownText(shown: number, leftOut: number): string {
  return `${shown} shown${leftOut > 0 ? ` · ${leftOut} left out` : ""}`;
}

function withheld(count: number): string {
  return count === 0 ? "none" : `${count} private ${count === 1 ? "entry" : "entries"}`;
}

/**
 * Exactly the text every agent gets at session start: shared entries only, never a private one.
 * The tab shows it rendered (by default) or verbatim, what goes into it and what was left out, and
 * whether Beacon has written it to the KB. Reading it moves nobody's "seen up to" cursor. The
 * budget and the view are in the address, next to the tab.
 */
export function DigestPreview({ slug }: { slug: string }) {
  const phone = useIsMobile();
  const [params, setParams] = useSearchParams();
  const budget = budgetOf(params.get("budget"));
  const view: View = params.get("view") === "text" ? "text" : "rendered";
  const query = useDigestPreview(slug, budget);
  const preview = query.data;

  function setParam(key: string, value: string | null) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value === null) next.delete(key);
        else next.set(key, value);
        return next;
      },
      { replace: true },
    );
  }

  if (query.error && !preview) {
    return (
      <PageError title="Could not load the digest" error={query.error} onRetry={() => void query.refetch()}>
        The ledger itself is unaffected.
      </PageError>
    );
  }
  if (!preview) {
    return (
      <div className="pk-digest-page">
        <Skeleton kind="card" count={2} label="Loading the digest" announce />
      </div>
    );
  }

  const viewSwitch = (
    <SegmentedTabs
      label="Digest view"
      items={VIEWS}
      value={view}
      fill={phone}
      onChange={(value) => setParam("view", value === "rendered" ? null : value)}
    />
  );
  const digestCard = (
    <Section
      tone="projects"
      icon={<ListIcon />}
      title="Digest"
      caption={
        phone
          ? preview.private_withheld > 0
            ? `${withheld(preview.private_withheld)} withheld`
            : "What an agent reads first"
          : "What an agent reads first: the ledger, condensed"
      }
      end={
        <>
          {!phone && viewSwitch}
          <CopyText text={preview.text} label={phone ? "Copy" : "Copy digest"} what={phone ? "digest" : undefined} />
        </>
      }
    >
      {phone && viewSwitch}
      <DigestBody preview={preview} view={view} />
    </Section>
  );

  return (
    <div className="pk-digest-page">
      {query.error && (
        <PageError title="Could not refresh the digest" error={query.error} tone="waiting" onRetry={() => void query.refetch()}>
          This is from the last time it loaded.
        </PageError>
      )}
      <div className="pk-columns" data-wide="digest">
        <div className="pk-stack">{digestCard}</div>
        <div className="pk-stack">
          <GoesIn
            preview={preview}
            budget={budget}
            refreshing={query.isFetching}
            onBudget={(value) => setParam("budget", value === DEFAULT_BUDGET ? null : String(value))}
            onRefresh={() => void query.refetch()}
          />
          <InTheKb slug={slug} />
        </div>
      </div>
    </div>
  );
}

/** "What goes in": the numbers behind the text, and the budget that bounds it. */
function GoesIn({
  preview,
  budget,
  refreshing,
  onBudget,
  onRefresh,
}: {
  preview: Preview;
  budget: number;
  refreshing: boolean;
  onBudget: (budget: number) => void;
  onRefresh: () => void;
}) {
  const phone = useIsMobile();
  return (
    <Section
      icon={<ListIcon />}
      title="What goes in"
      caption="Built from the ledger on request"
      end={
        <Button
          variant="ghost"
          size={phone ? "lg" : "sm"}
          iconOnly
          icon={<RefreshIcon />}
          loading={refreshing}
          aria-label="Refresh the digest"
          onClick={onRefresh}
        />
      }
    >
      <FactList labelWidth={88}>
        <FactRow label="Entries" mono value={shownText(preview.shown, preview.omitted)} />
        <FactRow label="Of those" mono value={`${preview.current} current · ${preview.proposed} proposed`} />
        {preview.sections.map((section) => (
          <FactRow
            key={section.key}
            label={SECTION_LABEL[section.key]}
            mono
            value={shownText(section.shown, section.left_out)}
          />
        ))}
        <FactRow label="Withheld" value={withheld(preview.private_withheld)} />
        <FactRow label="Length" mono value={`${formatCount(preview.chars)} of ${formatCount(preview.budget)} chars`} />
        <FactRow label="Tokens" mono value={`about ${formatCount(approxTokens(preview.chars))}`} />
        <FactRow label="As of" mono value={`seq ${preview.as_of_seq}`} />
      </FactList>
      <Select
        label="Budget"
        block={phone}
        value={String(budget)}
        options={BUDGET_ITEMS}
        onChange={(value) => onBudget(Number(value))}
      />
    </Section>
  );
}

/** "In the KB": the state of the digest page Beacon writes, or why there is none. */
function InTheKb({ slug }: { slug: string }) {
  const phone = useIsMobile();
  const query = useProjectKb(slug);
  const kb = query.data;
  const page = kb?.owned.find((write) => write.kind === "digest");
  const stuck = page && (page.state === "conflict" || page.state === "error");

  let body;
  if (query.isPending) body = <Skeleton kind="row" label="Loading the KB state" />;
  else if (!kb) body = <p className="pk-note">The KB state could not be read.</p>;
  else if (!kb.enabled) {
    body = <p className="pk-note">The KB integration is off, so the digest is not written anywhere.</p>;
  } else if (!kb.kb_path) {
    body = <p className="pk-note">This project has no KB path, so the digest is not written to the KB.</p>;
  } else if (!page) {
    body = <p className="pk-note">Beacon has not written the digest yet.</p>;
  } else {
    body = (
      <ul className="pk-list pk-inset">
        <KbWriteRow write={page} stack={phone} />
      </ul>
    );
  }
  return (
    <Section tone="machines" icon={<BookIcon />} title="In the KB" caption="Beacon writes this digest to the KB">
      {kb && !kb.writes_enabled && kb.enabled && kb.kb_path && (
        <Callout
          tone="idle"
          title="Read-only"
          extra={
            <>
              <code>BEACON_KB_WRITE_URL</code> is not set, so the page below is not kept up to date.
            </>
          }
        >
          KB writes are off.
        </Callout>
      )}
      {body}
      {stuck && (
        <Link className="pk-link-quiet" to={{ search: "?tab=kb" }}>
          Resolve it on the KB tab
        </Link>
      )}
    </Section>
  );
}
