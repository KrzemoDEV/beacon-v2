import { screen } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";
import { newUlid } from "../../api/ledger";
import {
  FakeEventSource,
  json,
  renderWithProviders,
  routeFetch,
} from "../../test/fakes";

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => vi.unstubAllGlobals());

test("stranded status rows raise a banner", async () => {
  routeFetch({
    "GET /api/sessions": () => json(200, []),
    "GET /api/ledger/health": () => json(200, { pending_reviews: 0, default_partition_rows: 3 }),
  });
  renderWithProviders("/sessions");
  expect(await screen.findByRole("alert")).toHaveTextContent(/3 ledger status entries/);
});

test("ULIDs sort by time and use the server's alphabet", () => {
  const first = newUlid(1_700_000_000_000);
  const second = newUlid(1_700_000_000_001);
  expect(first).toMatch(/^[0-9A-HJKMNP-TV-Z]{26}$/);
  expect(first.slice(0, 10) < second.slice(0, 10)).toBe(true);
});
