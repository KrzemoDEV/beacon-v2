import { render, screen } from "@testing-library/react";
import { KpiTile } from "./KpiTile";

test("a tile is a group named by its label, holding the number, the unit and the meta", () => {
  render(<KpiTile label="Needs you" value={2} unit="sessions" meta={<span>Oldest waits 6 min</span>} />);

  const tile = screen.getByRole("group", { name: "Needs you" });
  expect(tile).toHaveTextContent("2");
  expect(tile).toHaveTextContent("sessions");
  expect(tile).toHaveTextContent("Oldest waits 6 min");
});

test("two tiles keep their own labels", () => {
  render(
    <>
      <KpiTile label="Machines" value="3/4" />
      <KpiTile label="Projects" value={7} />
    </>,
  );
  expect(screen.getByRole("group", { name: "Machines" })).toHaveTextContent("3/4");
  expect(screen.getByRole("group", { name: "Projects" })).toHaveTextContent("7");
});
