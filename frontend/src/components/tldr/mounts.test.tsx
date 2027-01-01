import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { LedgerEntry } from "../../api/ledger";
import { message } from "../../test/chatFakes";
import { aiStatus, json, ledgerEntry, routeFetch } from "../../test/fakes";
import { sessionEvent } from "../../test/sessionFakes";
import { spec } from "../../test/taskFakes";
import { LONG_TEXT, tldr } from "../../test/tldrFakes";
import { StoredMessage } from "../chat/Message";
import { LedgerEntryCard } from "../project/LedgerEntryCard";
import { ReviewCard } from "../reviewQueue/ReviewCard";
import { TurnCard } from "../sessions/TurnCard";
import { SpecPanel } from "../tasks/SpecPanel";

// Which text each place asks for. The task page, the review page and the ADR draft have theirs in the
// tests of those views.

let fetchMock: ReturnType<typeof routeFetch>;
beforeEach(() => {
  fetchMock = routeFetch({
    "GET /api/ai/status": () => json(200, aiStatus()),
    "POST /api/tldrs": () => json(200, tldr()),
    "GET /api/tldrs/td1": () => json(200, tldr()),
  });
});
afterEach(() => vi.unstubAllGlobals());

const draw = (what: ReactElement) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>{what}</MemoryRouter>
    </QueryClientProvider>,
  );

async function asked(button: string | RegExp) {
  await userEvent.click(await screen.findByRole("button", { name: button }));
  const post = fetchMock.mock.calls.find(([url]) => url === "/api/tldrs");
  return JSON.parse(String(post?.[1]?.body)) as unknown;
}

/** Waited for, because a button comes only after the AI status was read. */
const noButton = () => expect(screen.findByRole("button", { name: /^Summarize/ }, { timeout: 200 })).rejects.toThrow();

const entry = (overrides: Partial<LedgerEntry> = {}) =>
  ledgerEntry({ id: "01JD", seq: 12, body: [{ kind: "text", text: LONG_TEXT }] as LedgerEntry["body"], ...overrides });
const card = (e: LedgerEntry) => (
  <LedgerEntryCard slug="demo" entry={e} writable lookup={{ pending: new Set() } as unknown as Parameters<typeof LedgerEntryCard>[0]["lookup"]} />
);
const proposal = (e: LedgerEntry) => (
  <ReviewCard
    item={{ project: "demo", subject: "db/pool", proposal: e, accepted: null, kb_ref: null, adr_preview_available: false } as Parameters<typeof ReviewCard>[0]["item"]}
    showProject={false}
    phone={false}
    onDecided={() => undefined}
  />
);

test("a ledger entry", async () => {
  draw(card(entry()));
  expect(await asked("Summarize #12")).toEqual({ kind: "ledger_entry", ref: "demo/01JD" });
});

test("a proposal", async () => {
  draw(proposal(entry({ type: "decision", status: "proposed" })));
  expect(await asked("Summarize db/pool")).toEqual({ kind: "ledger_entry", ref: "demo/01JD" });
});

describe("an entry no model may read has no button", () => {
  test.each([
    ["private", { visibility: "private" }],
    ["retracted", { retracted: true }],
    ["quarantined", { quarantined: true }],
  ] as [string, Partial<LedgerEntry>][])("%s", async (_name, overrides) => {
    draw(
      <>
        {card(entry(overrides))}
        {!overrides.retracted && proposal(entry({ type: "decision", status: "proposed", ...overrides }))}
      </>,
    );
    await noButton();
  });
});

test("an execution spec, once it is written", async () => {
  const panel = (long: ReturnType<typeof spec>) => (
    <SpecPanel spec={long} ai={aiStatus()} asking={false} askError={null} onGenerate={() => undefined} onSave={() => Promise.resolve()} saving={false} saveError={null} />
  );
  draw(panel(spec({ spec_id: "sp9", approach: [LONG_TEXT] })));
  expect(await asked("Summarize spec")).toEqual({ kind: "spec", ref: "sp9" });
});

test("a session's answer", async () => {
  const answer = sessionEvent("e7", "Stop", LONG_TEXT);
  draw(
    <TurnCard
      turn={{ number: 3, prompt: null, steps: [], answer } as unknown as Parameters<typeof TurnCard>[0]["turn"]}
      newest
      session={{ status: "idle", stale: false, cwd: null }}
      startsOpen
      narrow={false}
    />,
  );
  expect(await asked("Summarize the answer of turn 3")).toEqual({ kind: "session_answer", ref: "e7" });
});

describe("the orchestrator's answer", () => {
  test("a finished one", async () => {
    draw(<StoredMessage message={message(4, "assistant", LONG_TEXT)} last />);
    expect(await asked(/^Summarize the answer of/)).toEqual({ kind: "chat_answer", ref: "m4" });
  });

  test("not one that was cut short", async () => {
    draw(<StoredMessage message={message(4, "assistant", LONG_TEXT, { state: "interrupted" })} last />);
    await noButton();
  });
});
