import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, MemoryRouter } from "react-router";
import { RouterProvider } from "react-router/dom";
import { afterEach, vi } from "vitest";
import { stubViewport } from "../../test/viewport";
import { BackLink } from "./BackLink";
import { Button } from "./Button";
import { DetailHeader, MetaItem } from "./DetailHeader";
import { StatusPill } from "./StatusPill";

afterEach(() => vi.unstubAllGlobals());

test("the header's title is the page heading, with the subtitle after it", () => {
  render(
    <DetailHeader
      tone="waiting"
      title="studio"
      subtitle="billing-api"
      status={<StatusPill tone="waiting" />}
      flags={<StatusPill tone="accent" label="needs you" />}
      meta={<MetaItem mono>claude-code</MetaItem>}
      actions={<Button variant="primary">Ack</Button>}
    />,
  );

  expect(screen.getByRole("heading", { level: 1, name: "studio billing-api" })).toBeInTheDocument();
  expect(screen.getByText("waiting")).toBeInTheDocument();
  expect(screen.getByText("needs you")).toBeInTheDocument();
  expect(screen.getByText("claude-code")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Ack" })).toBeInTheDocument();
});

test("the slash between the title and the subtitle is not read out", () => {
  render(<DetailHeader tone="waiting" title="studio" subtitle="billing-api" />);

  expect(screen.getByText("/")).toHaveAttribute("aria-hidden", "true");
});

test("the heading's accessible name keeps a space between the title and the subtitle", () => {
  render(<DetailHeader tone="waiting" title="studio" subtitle="billing-api" />);

  expect(screen.getByRole("heading", { level: 1, name: "studio billing-api" })).toBeInTheDocument();
});

test("a page whose shell already has the h1 can ask for a lower level", () => {
  render(<DetailHeader tone="review" title="Fix the login" level={2} />);

  expect(screen.getByRole("heading", { level: 2, name: "Fix the login" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { level: 1 })).not.toBeInTheDocument();
});

test("a back link says where it goes: Back to Sessions", () => {
  render(
    <MemoryRouter>
      <BackLink to="/sessions">Sessions</BackLink>
    </MemoryRouter>,
  );

  const link = screen.getByRole("link", { name: "Back to Sessions" });
  expect(link).toHaveAttribute("href", "/sessions");
});

function backFrom(replace: boolean) {
  const router = createMemoryRouter(
    [
      { path: "/call", element: <BackLink to="/list" replace={replace}>LLM calls</BackLink> },
      { path: "/list", element: <p>The list</p> },
    ],
    { initialEntries: ["/call"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}

test("a back link goes to its list as a new history entry, so the browser's Back returns to the page", async () => {
  const router = backFrom(false);

  await userEvent.click(screen.getByRole("link", { name: "Back to LLM calls" }));

  expect(router.state.location.pathname).toBe("/list");
  expect(router.state.historyAction).toBe("PUSH");
});

test("a back link that replaces takes the page's own history entry, so Back does not return to it", async () => {
  const router = backFrom(true);

  await userEvent.click(screen.getByRole("link", { name: "Back to LLM calls" }));

  expect(router.state.location.pathname).toBe("/list");
  expect(router.state.historyAction).toBe("REPLACE");
});

test("actionsBelow puts the actions in a row under the header on a phone, and at its side on a desktop", () => {
  const header = <DetailHeader tone="working" title="Billing API" actionsBelow actions={<Button>Edit details</Button>} />;
  stubViewport(true);
  const phone = render(header);
  const edit = screen.getByRole("button", { name: "Edit details" });
  expect(phone.container.querySelector("header")?.contains(edit)).toBe(false);
  phone.unmount();

  stubViewport(false);
  const desktop = render(header);
  expect(desktop.container.querySelector("header")?.contains(screen.getByRole("button", { name: "Edit details" }))).toBe(true);
});
