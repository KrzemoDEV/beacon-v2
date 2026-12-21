import { useId } from "react";
import type { KbMcpSetup } from "../../api/kb";
import { PlugIcon } from "../icons";
import { Card, CopyField, SectionHeader } from "../ui";

/**
 * Machines: the commands that connect a machine's omp and Claude Code to the KB's own MCP
 * server (its search and notes). Run on the machine; the token goes from 1Password to a
 * file there and never through Beacon.
 */
export function KbMcpCard({ setup }: { setup: KbMcpSetup }) {
  const titleId = useId();
  const caption = setup.token_ref
    ? "Run on the machine: the token first, then the line for each agent it runs. The token goes from 1Password to ~/.config, never through Beacon."
    : "Run on the machine, the line for each agent it runs.";
  return (
    <Card as="section" aria-labelledby={titleId} className="mach-mcp">
      <SectionHeader id={titleId} icon={<PlugIcon />} title={`Knowledge base MCP · ${setup.name}`} caption={caption} />
      {setup.commands.map((c) => (
        <CopyField key={c.client} label={c.label} value={c.command} />
      ))}
    </Card>
  );
}
