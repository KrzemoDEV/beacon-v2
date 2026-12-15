import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { json, routeFetch } from "../test/fakes";
import { QuarantineMenuItem } from "./QuarantineMenuItem";
import { Menu } from "./ui";

afterEach(() => vi.unstubAllGlobals());

const live = {
  quarantine_id: "q1",
  source_kind: "session",
  source_id: "s1",
  project: null,
  reason: "from the panel",
  created_at: "2026-11-21T12:00:00Z",
  lifted_at: null,
};

function renderMenu() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Menu label="More actions">
        <QuarantineMenuItem sourceKind="session" sourceId="s1" name="studio · billing-api" />
      </Menu>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

test("quarantining asks first, and only the destructive button writes", async () => {
  let quarantined = false;
  const fetchMock = routeFetch({
    "GET /api/ledger/quarantine": () => json(200, quarantined ? [live] : []),
    "POST /api/ledger/quarantine": () => {
      quarantined = true;
      return json(201, live);
    },
  });
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: /Quarantine ledger/ }));

  const confirm = await screen.findByRole("dialog", { name: "Quarantine studio · billing-api?" });
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);

  await user.click(within(confirm).getByRole("button", { name: "Quarantine ledger" }));

  // Done: the menu closes and the focus is back on its button, which now offers the way back.
  await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  const button = screen.getByRole("button", { name: "More actions" });
  expect(button).toHaveFocus();
  await user.click(button);
  expect(await screen.findByRole("menuitem", { name: "Lift quarantine" })).toBeInTheDocument();
  const post = fetchMock.mock.calls.find(([, init]) => init?.method === "POST");
  expect(JSON.parse(String(post?.[1]?.body))).toMatchObject({ source_kind: "session", source_id: "s1" });
});

test("cancelling the confirmation writes nothing", async () => {
  const fetchMock = routeFetch({ "GET /api/ledger/quarantine": () => json(200, []) });
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: /Quarantine ledger/ }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
});

test("lifting runs at once; when it is done the menu closes and the focus is back on its button", async () => {
  let lifted = false;
  routeFetch({
    "GET /api/ledger/quarantine": () => json(200, lifted ? [] : [live]),
    "DELETE /api/ledger/quarantine/q1": () => {
      lifted = true;
      return json(200, { ...live, lifted_at: "2026-11-21T13:00:00Z" });
    },
  });
  const user = renderMenu();
  const button = screen.getByRole("button", { name: "More actions" });

  await user.click(button);
  await user.click(await screen.findByRole("menuitem", { name: "Lift quarantine" }));

  await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  expect(button).toHaveFocus();
});

test("a quarantined source offers Lift, which runs at once, and shows a refusal", async () => {
  routeFetch({
    "GET /api/ledger/quarantine": () => json(200, [live]),
    "DELETE /api/ledger/quarantine/q1": () => json(409, { detail: "already lifted" }),
  });
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Lift quarantine" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("already lifted");
  // A refusal keeps the menu open, with the reason in it.
  expect(screen.getByRole("menu")).toBeInTheDocument();
});

test("a refused quarantine says why inside the confirmation", async () => {
  routeFetch({
    "GET /api/ledger/quarantine": () => json(200, []),
    "POST /api/ledger/quarantine": () => json(403, { detail: "not allowed" }),
  });
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: /Quarantine ledger/ }));
  const confirm = await screen.findByRole("dialog");
  await user.click(within(confirm).getByRole("button", { name: "Quarantine ledger" }));

  expect(await within(confirm).findByRole("alert")).toHaveTextContent("not allowed");
});
