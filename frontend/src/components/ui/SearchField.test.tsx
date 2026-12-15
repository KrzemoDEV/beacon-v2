import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { SearchField } from "./SearchField";

function Host({ shortcut }: { shortcut?: string }) {
  const [value, setValue] = useState("");
  return (
    <>
      <input aria-label="Other" />
      <SearchField label="Search tasks" value={value} onChange={setValue} shortcut={shortcut} />
      <output aria-label="Typed">{value}</output>
    </>
  );
}

test("it is a search box named by its label that reports what is typed", async () => {
  const user = userEvent.setup();
  render(<Host />);

  await user.type(screen.getByRole("searchbox", { name: "Search tasks" }), "retry");

  expect(screen.getByLabelText("Typed")).toHaveTextContent("retry");
});

test("the shortcut key jumps to the field, but not while typing in another field", async () => {
  const user = userEvent.setup();
  render(<Host shortcut="/" />);
  const box = screen.getByRole("searchbox", { name: "Search tasks" });

  await user.keyboard("/");
  expect(box).toHaveFocus();
  expect(box).toHaveValue("");

  await user.click(screen.getByRole("textbox", { name: "Other" }));
  await user.keyboard("a/b");
  expect(box).not.toHaveFocus();
  expect(screen.getByRole("textbox", { name: "Other" })).toHaveValue("a/b");
});
