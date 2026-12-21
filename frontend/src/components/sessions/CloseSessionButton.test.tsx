import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, test, vi } from "vitest";
import { json, routeFetch, session } from "../../test/fakes";
import { CloseSessionButton } from "./CloseSessionButton";

afterEach(() => vi.unstubAllGlobals());

function renderButton() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <CloseSessionButton sessionId="s1" name="mac-mini · beacon" />
    </QueryClientProvider>,
  );
  return userEvent.setup();
}

const archived = session({ archived_at: "2026-11-21T13:00:00Z", archived_by: "owner", started_by_beacon: true });

test("closing asks first, then says what the machine was asked", async () => {
  const fetchMock = routeFetch({
    "POST /api/sessions/s1/close": () => json(200, { session: archived, kill: "sent", action_id: "a1" }),
  });
  const user = renderButton();

  await user.click(screen.getByRole("button", { name: "Close mac-mini · beacon" }));
  const confirm = await screen.findByRole("dialog", { name: "Close mac-mini · beacon?" });
  expect(fetchMock).not.toHaveBeenCalled();

  await user.click(within(confirm).getByRole("button", { name: "Close the session" }));

  expect(await screen.findByRole("status")).toHaveTextContent(/asked to stop the session and remove its terminal/);
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(1);
});

test("a machine with no agent connected says the session may still run", async () => {
  routeFetch({
    "POST /api/sessions/s1/close": () => json(200, { session: archived, kill: "agent_offline", action_id: null }),
  });
  const user = renderButton();

  await user.click(screen.getByRole("button", { name: "Close mac-mini · beacon" }));
  await user.click(await screen.findByRole("button", { name: "Close the session" }));

  expect(await screen.findByRole("status")).toHaveTextContent(/may still be running there/);
});

test("keeping it writes nothing", async () => {
  const fetchMock = routeFetch({});
  const user = renderButton();

  await user.click(screen.getByRole("button", { name: "Close mac-mini · beacon" }));
  await user.click(await screen.findByRole("button", { name: "Keep it" }));

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(fetchMock).not.toHaveBeenCalled();
});
