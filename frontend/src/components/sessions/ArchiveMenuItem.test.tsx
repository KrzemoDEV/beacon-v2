import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { json, routeFetch, session } from "../../test/fakes";
import { Menu } from "../ui";
import { ArchiveMenuItem } from "./ArchiveMenuItem";

afterEach(() => vi.unstubAllGlobals());

function renderMenu(archived = false) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <Menu label="More actions">
        <ArchiveMenuItem sessionId="s1" name="studio · billing-api" archived={archived} />
      </Menu>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const archivedSession = session({ archived_at: "2026-11-21T13:00:00Z", archived_by: "owner" });

test("archiving asks first, then says what happened on the machine", async () => {
  const fetchMock = routeFetch({
    "POST /api/sessions/s1/archive": () =>
      json(200, { session: archivedSession, kill: "agent_offline", action_id: null }),
  });
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Archive…" }));
  const confirm = await screen.findByRole("dialog", { name: "Archive studio · billing-api?" });
  expect(fetchMock).not.toHaveBeenCalled();

  await user.click(within(confirm).getByRole("button", { name: "Archive session" }));

  expect(await screen.findByRole("status")).toHaveTextContent(/No machine agent is connected/);
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
});

test("cancelling writes nothing", async () => {
  const fetchMock = routeFetch({});
  const user = renderMenu();

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Archive…" }));
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Cancel" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(fetchMock).not.toHaveBeenCalled();
});

test("an archived session offers Unarchive, which runs at once", async () => {
  const fetchMock = routeFetch({ "POST /api/sessions/s1/unarchive": () => json(200, session()) });
  const user = renderMenu(true);

  await user.click(screen.getByRole("button", { name: "More actions" }));
  await user.click(await screen.findByRole("menuitem", { name: "Unarchive" }));

  await waitFor(() => expect(screen.queryByRole("menu")).not.toBeInTheDocument());
  expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/sessions/s1/unarchive");
});
