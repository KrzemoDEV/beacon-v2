import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { BackLink } from "./BackLink";
import { Button } from "./Button";
import { DetailHeader, MetaItem } from "./DetailHeader";
import { StatusPill } from "./StatusPill";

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
