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
