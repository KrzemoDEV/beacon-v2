import type { Project } from "../../api/client";
import { machine } from "../../test/fakes";
import { machinesCaption, projectsCaption } from "./moreCaptions";

const NOW = Date.parse("2026-11-21T12:00:00Z");
const at = (secondsBefore: number) => new Date(NOW - secondsBefore * 1000).toISOString();

test("the machines line counts them and names the one that went quiet", () => {
  const machines = [
    machine({ machine_id: "a", name: "studio", last_seen_at: at(60) }),
    machine({ machine_id: "b", name: "build-box", last_seen_at: at(120) }),
    machine({ machine_id: "c", name: "laptop", last_seen_at: at(19 * 3600) }),
    machine({ machine_id: "d", name: "old", revoked_at: at(5), last_seen_at: at(99 * 3600) }),
  ];
  expect(machinesCaption(machines, 900, NOW)).toBe("3 machines · laptop offline 19 h");
});

test("the machines line says when everything reports, and when nothing was enrolled", () => {
  const reporting = [machine({ last_seen_at: at(30) })];
  expect(machinesCaption(reporting, 900, NOW)).toBe("1 machine · all reporting");
  expect(machinesCaption([], 900, NOW)).toBe("None enrolled yet");
});

test("more than one silent machine is counted, a machine that never reported says so", () => {
  const machines = [
    machine({ machine_id: "a", name: "studio", last_seen_at: at(30) }),
    machine({ machine_id: "b", name: "laptop", last_seen_at: at(2 * 3600) }),
    machine({ machine_id: "c", name: "nas", last_seen_at: null }),
  ];
  expect(machinesCaption(machines, 900, NOW)).toBe("3 machines · nas has not reported yet +1 more");
});

test("while the machines load the line is a static description", () => {
  expect(machinesCaption(undefined, 900, NOW)).not.toMatch(/\d/);
});

test("the projects line lists the names of the projects in use", () => {
  const project = (name: string, archived: boolean) =>
    ({ name, archived_at: archived ? "2026-11-01T00:00:00Z" : null }) as Project;
  expect(projectsCaption([project("billing-api", false), project("old", true), project("docs-site", false)])).toBe(
    "billing-api, docs-site",
  );
  expect(projectsCaption([])).toBe("No projects yet");
});
