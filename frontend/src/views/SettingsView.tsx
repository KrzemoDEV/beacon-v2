import { Fragment } from "react";
import { Outlet, useMatch } from "react-router";
import { AiStatusCard, aiFailing } from "../components/settings/AiStatusCard";
import { KbStatusCard, kbFailing } from "../components/settings/KbStatusCard";
import { LlmStatusCard, llmFailing } from "../components/settings/LlmStatusCard";
import { UnderlineTabs, type UnderlineItem } from "../components/ui";
import { useAiStatus, useActionPolicies, useAiRoles } from "../chat";
import { useKbStatus } from "../kb";
import { useLlmStatus } from "../llm";
import { useIsMobile } from "../useIsMobile";

/** The three integrations the first tab shows. */
const INTEGRATIONS = 3;

/**
 * Settings: three tabs, each its own route (`/settings` Integrations, `/settings/actions` Actions, `/settings/ai` AI).
 * The page's `h1` is the shell's.
 */
export function SettingsView() {
  const phone = useIsMobile();
  const policies = useActionPolicies();
  const onActions = useMatch("/settings/actions") !== null;
  const onAi = useMatch("/settings/ai") !== null;
  const roles = useAiRoles();
  const items: UnderlineItem[] = [
    { key: "integrations", to: "/settings", label: "Integrations", count: INTEGRATIONS },
    { key: "actions", to: "/settings/actions", label: "Actions", count: policies.data?.length },
    { key: "ai", to: "/settings/ai", label: "AI", count: roles.data?.roles.length },
  ];
  return (
    <section className="settings-page">
      <UnderlineTabs label="Settings sections" items={items} current={onActions ? "actions" : onAi ? "ai" : "integrations"} phone={phone} />
      <Outlet />
    </section>
  );
}

/**
 * Settings -> Integrations: the knowledge base, the AI endpoint and LLM tracing, side by side on
 * a desktop. On a phone a card that is failing comes first.
 */
export function IntegrationsPanel() {
  const phone = useIsMobile();
  const kb = useKbStatus();
  const ai = useAiStatus();
  const llm = useLlmStatus();
  const cards = [
    { key: "kb", failing: kbFailing(kb.data) || (kb.isError && !kb.data), card: <KbStatusCard query={kb} phone={phone} /> },
    { key: "ai", failing: aiFailing(ai.data) || (ai.isError && !ai.data), card: <AiStatusCard query={ai} phone={phone} /> },
    { key: "llm", failing: llmFailing(llm.data) || (llm.isError && !llm.data), card: <LlmStatusCard query={llm} phone={phone} /> },
  ];
  // A stable sort: the failing cards move up and keep their order.
  const shown = phone ? [...cards].sort((a, b) => Number(!!b.failing) - Number(!!a.failing)) : cards;
  return (
    <div className="settings-grid">
      {shown.map(({ key, card }) => (
        <Fragment key={key}>{card}</Fragment>
      ))}
    </div>
  );
}
