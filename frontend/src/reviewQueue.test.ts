import type { ReviewItem } from "./api/ledger";
import { ledgerEntry, project } from "./test/fakes";
import { adrName, confidenceTone, countByProject, inProject, projectOptions } from "./reviewQueue";

const item = (slug: string, seq: number): ReviewItem => ({
  project: slug,
  subject: `s/${seq}`,
  proposal: ledgerEntry({ seq, project: slug }),
  accepted: null,
  kb_ref: null,
  adr_preview_available: false,
});

describe("projectOptions", () => {
  const items = [item("billing-api", 1), item("field-app", 2), item("billing-api", 3)];
  const projects = [
    project({ slug: "zeta", name: "Zeta" }),
    project({ slug: "billing-api", name: "Billing API" }),
    project({ slug: "field-app", name: "Field App" }),
    project({ slug: "old", name: "Old (ledger)", archived_at: "2026-11-01T00:00:00Z" }),
  ];

  test("All projects first with the total, then projects with proposals most first, then the rest A-Z", () => {
    const options = projectOptions(items, projects, "");
    expect(options.map((o) => o.value)).toEqual(["", "billing-api", "field-app", "old", "zeta"]);
    expect(options[0]).toMatchObject({ label: "All projects", count: 3 });
    expect(options[1]).toMatchObject({ meta: "Billing API", count: 2, group: "With proposals" });
    expect(options[3]).toMatchObject({ meta: "Old (ledger) · archived", group: "Nothing waiting · A–Z" });
    expect(options[3].count).toBeUndefined();
  });

  test("a slug nobody has is still offered when it is the chosen one", () => {
    expect(projectOptions([], projects, "gone").map((o) => o.value)).toContain("gone");
  });

  test("filters and counts by project", () => {
    expect(inProject(items, "billing-api")).toHaveLength(2);
    expect(inProject(items, "")).toHaveLength(3);
    expect(countByProject(items).get("field-app")).toBe(1);
  });
});

test("confidence maps to a status hue and an unknown value has none", () => {
  expect(confidenceTone("High")).toBe("done");
  expect(confidenceTone("medium")).toBe("waiting");
  expect(confidenceTone("low")).toBe("error");
  expect(confidenceTone("certain")).toBeNull();
  expect(confidenceTone(null)).toBeNull();
});

test("an ADR page is named by its number", () => {
  expect(adrName("projects/billing-api/adr/ADR-003-rounding.md")).toBe("ADR-003");
  expect(adrName("notes/rounding.md")).toBe("notes/rounding.md");
});
