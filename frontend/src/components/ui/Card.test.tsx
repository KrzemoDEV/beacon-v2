import { render, screen } from "@testing-library/react";
import { Card } from "./Card";
import { SectionCount, SectionHeader } from "./SectionHeader";

test("a card with a labelled section header is a named region", () => {
  render(
    <Card as="section" aria-labelledby="needs" flush>
      <SectionHeader id="needs" title="Needs you" caption="Longest wait first" end={<SectionCount>{2}</SectionCount>} />
    </Card>,
  );

  expect(screen.getByRole("region", { name: "Needs you" })).toBeInTheDocument();
  expect(screen.getByText("Longest wait first")).toBeInTheDocument();
  expect(screen.getByText("2")).toBeInTheDocument();
});

test("the section title is a heading of the level asked for", () => {
  render(
    <>
      <SectionHeader title="Sessions" />
      <SectionHeader title="Waiting" level={3} size="sm" />
    </>,
  );
  expect(screen.getByRole("heading", { level: 2, name: "Sessions" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { level: 3, name: "Waiting" })).toBeInTheDocument();
});

test("a section header's icon is decoration", () => {
  const { container } = render(<SectionHeader title="Tasks" tone="tasks" icon={<svg />} />);
  expect(container.querySelector("[aria-hidden='true']")).not.toBeNull();
});

test("a card hands its element to a ref, whatever tag it draws", () => {
  const ref = { current: null as HTMLElement | null };
  render(
    <Card as="aside" ref={ref} aria-label="Call details" tabIndex={-1}>
      Body
    </Card>,
  );

  expect(ref.current).toBe(screen.getByRole("complementary", { name: "Call details" }));
});

test("a count in a section header is written with a thousands separator", () => {
  render(<SectionHeader title="Events" end={<SectionCount>{4821}</SectionCount>} />);

  expect(screen.getByText("4,821")).toBeInTheDocument();
});
