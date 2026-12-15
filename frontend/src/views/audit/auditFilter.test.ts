import type { AuditCounts } from "../../api/audit";
import {
  actorCounts,
  outcomeCounts,
  readSelection,
  toFilter,
  writeSelection,
} from "./auditFilter";

describe("the selection lives in the address, so a link keeps the filter", () => {
  test("nothing selected is all outcomes and anyone", () => {
    expect(readSelection(new URLSearchParams())).toEqual({ tab: "all", groups: [] });
  });

  test("a tab and chips round-trip through the query", () => {
    const params = writeSelection(new URLSearchParams(), { tab: "errors", groups: ["ai", "human"] });
    // Chips are written in the page's order, whatever order they were picked in.
    expect(params.toString()).toBe("outcome=errors&actor=human&actor=ai");
    expect(readSelection(params)).toEqual({ tab: "errors", groups: ["human", "ai"] });
  });

  test("the default selection leaves no trace in the address", () => {
    const params = writeSelection(new URLSearchParams("outcome=ok&actor=kb"), { tab: "all", groups: [] });
    expect(params.toString()).toBe("");
  });

  test("other parameters of the page are kept", () => {
    const params = writeSelection(new URLSearchParams("x=1"), { tab: "ok", groups: [] });
    expect(params.get("x")).toBe("1");
  });

  test("a word the page does not know is ignored, not sent to the server", () => {
    const params = new URLSearchParams("outcome=everything&actor=human&actor=nobody&actor=human");
    expect(readSelection(params)).toEqual({ tab: "all", groups: ["human"] });
  });
});

describe("what the server is asked for", () => {
  test("All and Anyone send no filter", () => {
    expect(toFilter({ tab: "all", groups: [] })).toEqual({ outcomes: [], kinds: [] });
  });

  test("Denied also asks for refused: the two are one tab", () => {
    expect(toFilter({ tab: "denied", groups: [] }).outcomes).toEqual(["denied", "refused"]);
  });

  test("a chip asks for every stored kind it groups", () => {
    expect(toFilter({ tab: "ok", groups: ["ai", "machine"] })).toEqual({
      outcomes: ["ok"],
      kinds: ["orchestrator", "policy", "machine", "agent_conn"],
    });
  });
});

const counts = (overrides: Partial<AuditCounts> = {}): AuditCounts => ({
  total: 0,
  by_outcome: { ok: 0, error: 0, denied: 0, refused: 0 },
  by_actor_kind: {
    human: 0,
    machine: 0,
    session: 0,
    orchestrator: 0,
    kb: 0,
    policy: 0,
    agent_conn: 0,
    system: 0,
  },
  ...overrides,
});

test("the tabs show their true totals: Denied adds refused, All adds everything", () => {
  const result = outcomeCounts(
    counts({ by_outcome: { ok: 4687, error: 38, denied: 90, refused: 6 } }),
  );
  expect(result).toEqual({ all: 4821, errors: 38, denied: 96, ok: 4687 });
});

test("a chip shows the sum of the kinds it groups", () => {
  const result = actorCounts(
    counts({
      by_actor_kind: {
        human: 612,
        orchestrator: 400,
        policy: 18,
        session: 1904,
        machine: 1500,
        agent_conn: 102,
        kb: 96,
        system: 189,
      },
    }),
  );
  expect(result).toEqual({ human: 612, ai: 418, session: 1904, machine: 1602, kb: 96, system: 189 });
});
