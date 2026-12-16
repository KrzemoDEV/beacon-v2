import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { Button } from "./Button";
import { LinkButton } from "./LinkButton";

test("a button never submits a form by accident", async () => {
  const user = userEvent.setup();
  const onClick = vi.fn();
  const onSubmit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
  render(
    <form onSubmit={onSubmit}>
      <Button onClick={onClick}>Reject</Button>
    </form>,
  );

  await user.click(screen.getByRole("button", { name: "Reject" }));

  expect(onClick).toHaveBeenCalledOnce();
  expect(onSubmit).not.toHaveBeenCalled();
});

test("a submit button submits", async () => {
  const user = userEvent.setup();
  const onSubmit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
  render(
    <form onSubmit={onSubmit}>
      <Button type="submit">Save</Button>
    </form>,
  );

  await user.click(screen.getByRole("button", { name: "Save" }));

  expect(onSubmit).toHaveBeenCalledOnce();
});

test("a loading button is busy and ignores clicks, but stays focusable under its own name", async () => {
  const user = userEvent.setup();
  const onClick = vi.fn();
  render(
    <Button loading onClick={onClick}>
      Saving
    </Button>,
  );
  const button = screen.getByRole("button", { name: "Saving" });

  await user.click(button);
  button.focus();
  await user.keyboard("{Enter}");

  expect(button).toHaveAttribute("aria-busy", "true");
  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).not.toBeDisabled();
  expect(button).toHaveFocus();
  expect(onClick).not.toHaveBeenCalled();
});

test("a loading submit button does not submit its form again", async () => {
  const user = userEvent.setup();
  const onSubmit = vi.fn((event: { preventDefault: () => void }) => event.preventDefault());
  render(
    <form onSubmit={onSubmit}>
      <Button type="submit" loading>
        Saving
      </Button>
    </form>,
  );

  await user.click(screen.getByRole("button", { name: "Saving" }));

  expect(onSubmit).not.toHaveBeenCalled();
});

test("a button that is not loading is not marked busy", () => {
  render(<Button>Save</Button>);
  expect(screen.getByRole("button", { name: "Save" })).not.toHaveAttribute("aria-busy");
});

test("a disabled button cannot be clicked", async () => {
  const user = userEvent.setup();
  const onClick = vi.fn();
  render(
    <Button disabled onClick={onClick}>
      Ack
    </Button>,
  );

  await user.click(screen.getByRole("button", { name: "Ack" }));

  expect(onClick).not.toHaveBeenCalled();
});

test("an icon-only button is named by its aria-label", () => {
  render(<Button iconOnly aria-label="More actions" icon={<svg aria-hidden="true" />} />);

  expect(screen.getByRole("button", { name: "More actions" })).toBeInTheDocument();
});

test("a link button to a route navigates in the panel", () => {
  render(
    <MemoryRouter>
      <LinkButton to="/sessions/s1" variant="ghost">
        Open session
      </LinkButton>
    </MemoryRouter>,
  );

  expect(screen.getByRole("link", { name: "Open session" })).toHaveAttribute("href", "/sessions/s1");
});

test("a link button to another site is a plain link that tells it nothing about this one", () => {
  render(
    <MemoryRouter>
      <LinkButton href="https://example.com/pull/7">Open on GitHub</LinkButton>
    </MemoryRouter>,
  );

  const link = screen.getByRole("link", { name: "Open on GitHub" });
  expect(link).toHaveAttribute("href", "https://example.com/pull/7");
  expect(link).toHaveAttribute("rel", "noreferrer");
});

test("an icon-only link is named by its aria-label", () => {
  render(
    <MemoryRouter>
      <LinkButton to="/tasks" iconOnly aria-label="All tasks" icon={<svg aria-hidden="true" />} />
    </MemoryRouter>,
  );

  expect(screen.getByRole("link", { name: "All tasks" })).toBeInTheDocument();
});

test("a button hands its element to a ref, a link button too", () => {
  const button = { current: null as HTMLButtonElement | null };
  const link = { current: null as HTMLAnchorElement | null };
  render(
    <MemoryRouter>
      <Button ref={button}>Reply</Button>
      <LinkButton ref={link} to="/tasks">
        Tasks
      </LinkButton>
    </MemoryRouter>,
  );

  expect(button.current).toBe(screen.getByRole("button", { name: "Reply" }));
  expect(link.current).toBe(screen.getByRole("link", { name: "Tasks" }));
});

test("an aria-disabled button keeps focus, is announced as unavailable, and ignores clicks", async () => {
  const user = userEvent.setup();
  const onClick = vi.fn();
  render(
    <>
      <Button aria-disabled aria-describedby="why" onClick={onClick}>
        Reply
      </Button>
      <p id="why">Replies are switched off.</p>
    </>,
  );
  const button = screen.getByRole("button", { name: "Reply" });

  await user.click(button);
  button.focus();
  await user.keyboard("{Enter}");

  expect(button).toHaveAttribute("aria-disabled", "true");
  expect(button).toHaveAccessibleDescription("Replies are switched off.");
  expect(button).toHaveFocus();
  expect(onClick).not.toHaveBeenCalled();
});

test("aria-disabled false leaves the button working", async () => {
  const onClick = vi.fn();
  render(
    <Button aria-disabled={false} onClick={onClick}>
      Reply
    </Button>,
  );

  await userEvent.click(screen.getByRole("button", { name: "Reply" }));

  expect(onClick).toHaveBeenCalledOnce();
});
