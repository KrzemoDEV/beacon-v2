import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, vi } from "vitest";
import { json, routeFetch } from "../test/fakes";
import { LoginView } from "./LoginView";

afterEach(() => vi.unstubAllGlobals());

const password = () => screen.getByLabelText("Password");

test("one h1 names the screen, and the password field is where typing starts", () => {
  render(<LoginView onLoggedIn={() => undefined} />);
  expect(screen.getAllByRole("heading", { level: 1 }).map((h) => h.textContent)).toEqual(["Log in"]);
  expect(password()).toHaveFocus();
  // The browser's password manager fills a saved password.
  expect(password()).toHaveAttribute("autocomplete", "current-password");
  expect(password()).toHaveAttribute("type", "password");
});

test("Log in stays disabled until a password is typed", async () => {
  render(<LoginView onLoggedIn={() => undefined} />);
  const button = screen.getByRole("button", { name: "Log in" });
  expect(button).toBeDisabled();
  await userEvent.type(password(), "secret");
  expect(button).toBeEnabled();
});

test("a good password calls onLoggedIn", async () => {
  routeFetch({ "POST /api/auth/login": () => json(204, null) });
  const onLoggedIn = vi.fn();
  render(<LoginView onLoggedIn={onLoggedIn} />);
  await userEvent.type(password(), "right");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  await vi.waitFor(() => expect(onLoggedIn).toHaveBeenCalled());
});

test("a wrong password is said under the field, which is marked invalid and keeps what was typed", async () => {
  routeFetch({ "POST /api/auth/login": () => json(401, { detail: "wrong password" }) });
  render(<LoginView onLoggedIn={() => undefined} />);
  expect(password()).not.toHaveAttribute("aria-invalid");
  await userEvent.type(password(), "nope");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));

  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Wrong password. Check Caps Lock and try again.");
  expect(password()).toHaveAttribute("aria-invalid", "true");
  // The message is the field's description, so it is read with the field.
  expect(password()).toHaveAccessibleDescription(/Wrong password/);
  expect(password()).toHaveValue("nope");
  expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
});

test("another failure shows its own message", async () => {
  routeFetch({ "POST /api/auth/login": () => json(500, { detail: "the database is down" }) });
  render(<LoginView onLoggedIn={() => undefined} />);
  await userEvent.type(password(), "x");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("the database is down");
});

test("a hint appears while Caps Lock is on and goes when it is off or the field is left", () => {
  render(<LoginView onLoggedIn={() => undefined} />);
  expect(screen.queryByText("Caps Lock is on.")).toBeNull();

  fireEvent.keyDown(password(), { key: "A", modifierCapsLock: true });
  expect(screen.getByText("Caps Lock is on.")).toBeInTheDocument();
  expect(password()).toHaveAccessibleDescription("Caps Lock is on.");

  fireEvent.keyUp(password(), { key: "CapsLock", modifierCapsLock: false });
  expect(screen.queryByText("Caps Lock is on.")).toBeNull();

  fireEvent.keyDown(password(), { key: "A", modifierCapsLock: true });
  fireEvent.blur(password());
  expect(screen.queryByText("Caps Lock is on.")).toBeNull();
});

test("while the login runs the form is busy and a second submit sends nothing", async () => {
  let finish: (response: Response) => void = () => undefined;
  const fetchMock = routeFetch({
    "POST /api/auth/login": () => new Promise<Response>((resolve) => (finish = resolve)),
  });
  render(<LoginView onLoggedIn={() => undefined} />);
  await userEvent.type(password(), "right");
  const button = screen.getByRole("button", { name: "Log in" });
  await userEvent.click(button);

  expect(button).toHaveAttribute("aria-busy", "true");
  // Another click and another Enter while the first request is out.
  await userEvent.click(button);
  await userEvent.type(password(), "{Enter}");
  const logins = () => fetchMock.mock.calls.filter(([url]) => url === "/api/auth/login").length;
  expect(logins()).toBe(1);

  await act(async () => finish(json(401, { detail: "wrong password" })));
  expect(await screen.findByRole("alert")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Log in" })).not.toHaveAttribute("aria-busy");
});

describe("too many failed attempts", () => {
  beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
  afterEach(() => vi.useRealTimers());

  const tooMany = (retryAfter?: string) => () =>
    new Response(JSON.stringify({ detail: "slow down" }), {
      status: 429,
      headers: retryAfter ? { "Retry-After": retryAfter } : {},
    });

  async function lockOut(retryAfter?: string) {
    const fetchMock = routeFetch({ "POST /api/auth/login": tooMany(retryAfter) });
    render(<LoginView onLoggedIn={() => undefined} />);
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).type(password(), "nope{Enter}");
    return fetchMock;
  }

  test("an amber callout and a button that counts down the server's Retry-After", async () => {
    await lockOut("861");

    const callout = await screen.findByRole("alert");
    expect(callout).toHaveTextContent("Too many failed attempts");
    const button = screen.getByRole("button", { name: "Try again in 14:21" });
    expect(button).toBeDisabled();

    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByRole("button", { name: "Try again in 14:20" })).toBeDisabled();
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(screen.getByRole("button", { name: "Try again in 13:20" })).toBeInTheDocument();
  });

  test("the count is not announced as it runs; the end is, once", async () => {
    await lockOut("10");
    await screen.findByRole("button", { name: /Try again in/ });
    const status = screen.getByRole("status");
    // The pause was announced by the callout; nothing is said while the seconds go by.
    expect(status).toHaveTextContent("");
    const button = screen.getByRole("button", { name: /Try again in/ });
    expect(button.closest("[aria-live]")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(status).toHaveTextContent("");

    await act(() => vi.advanceTimersByTimeAsync(5_100));
    expect(status).toHaveTextContent("You can try again now.");
  });

  test("at zero the button is Log in again and the callout is gone", async () => {
    const fetchMock = await lockOut("3");
    await screen.findByRole("button", { name: "Try again in 0:03" });

    await act(() => vi.advanceTimersByTimeAsync(3_100));
    const button = await screen.findByRole("button", { name: "Log in" });
    expect(button).toBeEnabled();
    expect(screen.queryByText("Too many failed attempts")).toBeNull();
    expect(password()).toHaveValue("nope");

    // And it logs in again.
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(button);
    await vi.waitFor(() =>
      expect(fetchMock.mock.calls.filter(([url]) => url === "/api/auth/login")).toHaveLength(2),
    );
  });

  test("a second refusal starts the countdown over from the new Retry-After", async () => {
    const answers = [tooMany("3"), tooMany("120")];
    const fetchMock = routeFetch({ "POST /api/auth/login": () => answers.shift()!() });
    render(<LoginView onLoggedIn={() => undefined} />);
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    await user.type(password(), "nope{Enter}");
    await screen.findByRole("button", { name: "Try again in 0:03" });
    await act(() => vi.advanceTimersByTimeAsync(3_100));
    await user.click(await screen.findByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("button", { name: "Try again in 2:00" })).toBeDisabled();
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/auth/login")).toHaveLength(2);
  });

  test("leaving the screen mid-countdown leaves no timer running", async () => {
    routeFetch({ "POST /api/auth/login": tooMany("600") });
    const { unmount } = render(<LoginView onLoggedIn={() => undefined} />);
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).type(password(), "nope{Enter}");
    await screen.findByRole("button", { name: /Try again in/ });
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  test("without a Retry-After the wait is a minute", async () => {
    await lockOut();
    expect(await screen.findByRole("button", { name: "Try again in 1:00" })).toBeDisabled();
  });
});
