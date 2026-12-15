import { render, screen } from "@testing-library/react";
import { Tag } from "./Tag";

test("a tag is its words; the icon is decoration", () => {
  const { container } = render(
    <Tag tone="waiting" icon={<svg />}>
      P2
    </Tag>,
  );

  expect(screen.getByText("P2")).toBeInTheDocument();
  expect(container.querySelector("svg")?.parentElement).toHaveAttribute("aria-hidden", "true");
});

test("a long label that may be cut still has its full text as the tag's title", () => {
  render(<Tag title="orchestrator-fast-2026-12-01-preview">orchestrator-fast-2026-12-01-preview</Tag>);

  expect(screen.getByTitle("orchestrator-fast-2026-12-01-preview")).toHaveClass("ui-tag");
});
