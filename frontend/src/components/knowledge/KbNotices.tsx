import { BookIcon } from "../settings/icons";
import { CopyButton } from "../CopyButton";
import { Callout } from "../ui";
import { Section } from "./Section";
import { LinkKbFolder } from "./LinkKbFolder";

/**
 * The KB integration is off (no `BEACON_KB_URL`): a grey callout that names the variable and what
 * to do, and a short card on what a KB gives the project. Grey, not red: nothing is broken, a
 * feature is not set up.
 */
export function KbOffNotice() {
  return (
    <div className="pk-stack">
      <Callout
        tone="idle"
        level={2}
        icon={<BookIcon />}
        title="The KB integration is off"
        actions={<CopyButton value="BEACON_KB_URL" what="the variable name" text="Copy variable name" />}
      >
        Beacon is not connected to a knowledge base, so it cannot read ADRs and canonical pages or write its
        digest. Set <code>BEACON_KB_URL</code> in the server&rsquo;s environment (and{" "}
        <code>BEACON_KB_WRITE_URL</code> to let Beacon write), then restart.
      </Callout>
      <Section icon={<BookIcon />} title="What you get with a KB">
        <ul className="pk-bullets">
          <li>ADRs and canonical pages agents read before they start</li>
          <li>Accepted ledger decisions turned into ADRs</li>
          <li>The digest and daily notes written for you</li>
        </ul>
      </Section>
    </div>
  );
}

/**
 * The KB is connected but this project has no folder in it: a callout with the one yellow action
 * of the tab, linking a folder. `onLinked` says where the focus goes once the callout is gone.
 */
export function NoKbPath({ slug, name, onLinked }: { slug: string; name: string; onLinked: () => void }) {
  return (
    <Callout
      tone="idle"
      level={2}
      icon={<BookIcon />}
      title="No KB folder for this project"
      actions={<LinkKbFolder slug={slug} onLinked={onLinked} />}
    >
      The knowledge base is connected, but {name} has no KB path, so agents get no ADRs or canonical pages and
      Beacon writes nothing for it.
    </Callout>
  );
}
