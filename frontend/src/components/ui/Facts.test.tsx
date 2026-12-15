import { render, screen, within } from "@testing-library/react";
import { Button } from "./Button";
import { FactList, FactRow, FactStack } from "./Facts";

test("facts are a description list: each label names its value", () => {
  render(
    <FactList>
      <FactRow label="Directory" value="/Users/dev/code" mono action={<Button>Copy</Button>} />
      <FactRow label="Branch" value="main" />
    </FactList>,
  );

  const terms = screen.getAllByRole("term").map((term) => term.textContent);
  expect(terms).toEqual(["Directory", "Branch"]);
  expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
  expect(screen.getAllByRole("definition")[0]).toHaveTextContent("/Users/dev/code");
});

test("an on fact says On in words next to its lamp, an off one says Off", () => {
  const { container } = render(
    <FactList>
      <FactStack label="Writes" value="On" state="on" layout="row" />
      <FactStack label="Embeddings" value="Off" state="off" />
    </FactList>,
  );

  expect(screen.getByText("On")).toBeInTheDocument();
  expect(screen.getByText("Off")).toBeInTheDocument();
  const lamps = container.querySelectorAll(".ui-lamp");
  expect(lamps[0]).not.toHaveAttribute("data-hollow");
  expect(lamps[1]).toHaveAttribute("data-hollow", "true");
  expect(within(container).getAllByRole("term")).toHaveLength(2);
});
