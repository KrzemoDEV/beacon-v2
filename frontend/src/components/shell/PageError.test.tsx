import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, vi } from "vitest";
import { ApiError } from "../../api/client";
import { stubViewport } from "../../test/viewport";
import { PageError } from "./PageError";

afterEach(() => vi.unstubAllGlobals());

const unavailable = new ApiError(503, "the database is not reachable", {
  method: "GET",
  path: "/api/sessions",
  statusText: "Service Unavailable",
});

test("it says what failed, what still works and the request to copy into a report, and is announced", () => {
  render(
    <PageError title="Could not load sessions" error={unavailable} onRetry={() => undefined}>
      Sessions keep reporting and are stored when it is back.
    </PageError>,
  );
  const alert = screen.getByRole("alert");
  expect(alert).toHaveTextContent("Could not load sessions");
  expect(alert).toHaveTextContent("The server answered 503: the database is not reachable.");
  expect(alert).toHaveTextContent("Sessions keep reporting and are stored when it is back.");
  expect(screen.getByText("GET /api/sessions · 503 Service Unavailable")).toBeInTheDocument();
});

test("Retry asks the page to load again", async () => {
  const onRetry = vi.fn();
  render(<PageError title="Could not load sessions" error={unavailable} onRetry={onRetry} />);
  await userEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(onRetry).toHaveBeenCalledTimes(1);
});

test("without a way to retry there is no Retry button", () => {
  render(<PageError title="Could not load sessions" error={unavailable} />);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

test("a request that got no answer is said in words, with what the browser reported", () => {
  render(<PageError title="Could not load tasks" error={new TypeError("Failed to fetch")} />);
  expect(screen.getByRole("alert")).toHaveTextContent("The panel could not reach the server.");
  expect(screen.getByText("TypeError: Failed to fetch")).toBeInTheDocument();
});

test("Retry is the 44 px target on a phone", () => {
  stubViewport(true);
  render(<PageError title="Could not load sessions" error={unavailable} onRetry={() => undefined} />);

  expect(screen.getByRole("button", { name: "Retry" })).toHaveAttribute("data-size", "lg");
});
