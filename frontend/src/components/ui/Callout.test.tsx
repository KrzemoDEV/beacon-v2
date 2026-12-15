import { render, screen } from "@testing-library/react";
import { Button } from "./Button";
import { Callout } from "./Callout";

test("a callout shows the title, the body, the extra line and the actions", () => {
  render(
    <Callout tone="waiting" title="Waiting for permission" extra="Reply or allow it." actions={<Button>Reply</Button>}>
      Allow Bash: alembic upgrade head?
    </Callout>,
  );

  expect(screen.getByText("Waiting for permission")).toBeInTheDocument();
  expect(screen.getByText("Allow Bash: alembic upgrade head?")).toBeInTheDocument();
  expect(screen.getByText("Reply or allow it.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Reply" })).toBeInTheDocument();
});

test("a callout is not an alert unless it is asked to be one", () => {
  const { rerender } = render(
    <Callout tone="idle" title="Note">
      Body
    </Callout>,
  );
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();

  rerender(
    <Callout tone="error" title="Save failed" alert>
      The server said no.
    </Callout>,
  );
  expect(screen.getByRole("alert")).toHaveTextContent("The server said no.");
});

test("the body can hold block content", () => {
  const { container } = render(
    <Callout tone="error" title="Failed">
      <pre>make: *** [test] Error 1</pre>
    </Callout>,
  );

  // A <pre> inside a <p> would be invalid markup and the browser would split the paragraph.
  expect(container.querySelector("p pre")).toBeNull();
  expect(screen.getByText(/make: \*\*\*/)).toBeInTheDocument();
});

test("the title is a heading of the level asked for, and plain text otherwise", () => {
  const { rerender } = render(
    <Callout tone="waiting" title="Waiting for permission">
      Allow it?
    </Callout>,
  );
  expect(screen.queryByRole("heading")).not.toBeInTheDocument();

  rerender(
    <Callout tone="waiting" title="Waiting for permission" level={3}>
      Allow it?
    </Callout>,
  );
  expect(screen.getByRole("heading", { level: 3, name: "Waiting for permission" })).toBeInTheDocument();
});

test("a compact callout keeps the title, the body, the extra line and the actions in one row", () => {
  render(
    <Callout tone="done" compact level={2} title="Review model · approve" extra="3 findings" actions={<Button>Show findings</Button>}>
      Small, careful change.
    </Callout>,
  );

  expect(screen.getByRole("heading", { level: 2, name: "Review model · approve" })).toBeInTheDocument();
  expect(screen.getByText("Small, careful change.")).toBeInTheDocument();
  expect(screen.getByText("3 findings")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Show findings" })).toBeInTheDocument();
});
