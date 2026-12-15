/// <reference types="vite/client" />
import { ACTOR_GROUPS, actorGroup, kindsOf } from "./actorKinds";

// The backend's own list of stored actor kinds, read from the committed OpenAPI document
// (the generated types cannot be iterated). A kind added there without a chip fails here.
const openapi = import.meta.glob<string>("../../api/openapi.json", {
  query: "?raw",
  import: "default",
  eager: true,
});

type Parameter = { name: string; schema: { anyOf: { items?: { enum?: string[] } }[] } };

function storedKinds(): string[] {
  const document = JSON.parse(Object.values(openapi)[0]) as {
    paths: Record<string, { get: { parameters: Parameter[] } }>;
  };
  const parameter = document.paths["/api/audit"].get.parameters.find((p) => p.name === "actor_kind");
  const kinds = parameter?.schema.anyOf.find((option) => option.items?.enum)?.items?.enum;
  if (!kinds) throw new Error("the audit route lists no actor kinds");
  return kinds;
}

test("every stored actor kind belongs to a chip", () => {
  const kinds = storedKinds();
  expect(kinds.length).toBeGreaterThan(0);
  for (const kind of kinds) {
    expect(actorGroup(kind), kind).not.toBe("other");
  }
});

test("the chips group the kinds as the owner decided", () => {
  expect(actorGroup("human")).toBe("human");
  expect(actorGroup("orchestrator")).toBe("ai");
  expect(actorGroup("policy")).toBe("ai");
  expect(actorGroup("session")).toBe("session");
  expect(actorGroup("machine")).toBe("machine");
  expect(actorGroup("agent_conn")).toBe("machine");
  expect(actorGroup("kb")).toBe("kb");
  expect(actorGroup("system")).toBe("system");
});

test("a kind from a newer or older backend is 'other', not a crash", () => {
  expect(actorGroup("anonymous")).toBe("other");
  expect(actorGroup("")).toBe("other");
  // Object.prototype names are not kinds.
  expect(actorGroup("constructor")).toBe("other");
});

test("a chip filters on every kind it groups, and the chips together cover every kind", () => {
  expect(kindsOf("ai")).toEqual(["orchestrator", "policy"]);
  expect(kindsOf("machine")).toEqual(["machine", "agent_conn"]);
  const covered = ACTOR_GROUPS.flatMap((group) => kindsOf(group.id)).sort();
  expect(covered).toEqual(storedKinds().sort());
});

test("the chips come in the order Human, AI, Session, Machine, KB, System", () => {
  expect(ACTOR_GROUPS.map((group) => group.label)).toEqual([
    "Human",
    "AI",
    "Session",
    "Machine",
    "KB",
    "System",
  ]);
});
