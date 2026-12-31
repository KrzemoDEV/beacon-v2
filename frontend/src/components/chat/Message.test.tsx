import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render as renderBare, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement, ReactNode } from "react";
import { describe, expect, test } from "vitest";
import type { ChatMessage } from "../../api/chat";
import { stubViewport } from "../../test/viewport";
import { ChatMarkdown, StoredMessage } from "./Message";

/** An answer offers its summary, which reads the AI status from the cache. */
function render(what: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, enabled: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderBare(what, { wrapper });
}

function answer(content: string): ChatMessage {
  return {
    message_id: "m1",
    seq: 1,
    role: "assistant",
    content,
    tool_calls: null,
    tool_call_id: null,
    tool_name: null,
    untrusted: false,
    model: "local-model",
    state: "complete",
    created_at: "2026-12-03T10:00:00Z",
  } as ChatMessage;
}

describe("the orchestrator's answer", () => {
  test("is formatted: a heading, a list, a table and code are real elements", () => {
    const text = [
      "### Sessions",
      "",
      "- **two** are live",
      "- one is `idle`",
      "",
      "| name | status |",
      "| --- | --- |",
      "| api | working |",
      "",
      "```",
      "docker compose ps",
      "```",
    ].join("\n");
    render(<StoredMessage message={answer(text)} last={false} />);
    expect(screen.getByRole("heading", { name: "Sessions" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    const table = screen.getByRole("table");
    expect(within(table).getByRole("cell", { name: "working" })).toBeInTheDocument();
    expect(screen.getByText("docker compose ps")).toBeInTheDocument();
    expect(screen.getByText("two").tagName).toBe("STRONG");
  });

  test("a heading with bold in it, as models write them, shows no asterisks", () => {
    const { container } = render(
      <StoredMessage message={answer("### \u2705 **Work rules**\n\n- **Never** act alone")} last={false} />,
    );
    const heading = screen.getByRole("heading", { name: "\u2705 Work rules" });
    expect(within(heading).getByText("Work rules").tagName).toBe("STRONG");
    expect(container).not.toHaveTextContent("**");
  });

  test("never becomes markup or a link, whatever the model echoes", () => {
    const text = "<img src=x onerror=alert(1)> [click](javascript:alert(1)) <script>boom()</script>";
    const { container } = render(<StoredMessage message={answer(text)} last={false} />);
    expect(container.querySelector("img, script, a")).toBeNull();
    expect(container).toHaveTextContent("<img src=x onerror=alert(1)>");
    expect(container).toHaveTextContent("<script>boom()</script>");
  });

  test("a streamed, unfinished answer keeps its cursor at the end of the last block", () => {
    const { container } = render(
      <ChatMarkdown text={"Two sessions\n\n```\nunfinished"} tail={<span data-testid="cursor" />} />,
    );
    const cursor = screen.getByTestId("cursor");
    expect(container.querySelector("pre")).toContainElement(cursor);
  });
});

describe("a long answer on a phone", () => {
  const long = "Two things are holding the project up. ".repeat(12);

  test("is cut until the whole answer is asked for, and can be folded again", async () => {
    stubViewport(true);
    render(<StoredMessage message={answer(long)} last={false} />);
    const toggle = screen.getByRole("button", { name: "Show the whole answer" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(toggle);
    const fold = screen.getByRole("button", { name: "Show less" });
    expect(fold).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(fold);
    expect(screen.getByRole("button", { name: "Show the whole answer" })).toBeInTheDocument();
  });

  test("is not cut when it is the newest answer: that is what you came to read", () => {
    stubViewport(true);
    render(<StoredMessage message={answer(long)} last />);
    expect(screen.queryByRole("button", { name: "Show the whole answer" })).not.toBeInTheDocument();
  });

  test("is whole on a desktop", () => {
    stubViewport(false);
    render(<StoredMessage message={answer(long)} last={false} />);
    expect(screen.queryByRole("button", { name: "Show the whole answer" })).not.toBeInTheDocument();
  });
});

describe("the model named on an answer", () => {
  test("is left out on a phone when it is the one the header already names", () => {
    stubViewport(true);
    render(<StoredMessage message={answer("Hi")} last={false} currentModel="local-model" />);
    expect(screen.queryByText("local-model")).not.toBeInTheDocument();
  });

  test("is kept on a phone when the conversation has since changed model", () => {
    stubViewport(true);
    render(<StoredMessage message={answer("Hi")} last={false} currentModel="other-model" />);
    expect(screen.getByText("local-model")).toBeInTheDocument();
  });

  test("is always named on a desktop", () => {
    stubViewport(false);
    render(<StoredMessage message={answer("Hi")} last={false} currentModel="local-model" />);
    expect(screen.getByText("local-model")).toBeInTheDocument();
  });
});

test("your own message is not announced again when the stored copy replaces the pending one", () => {
  const { container } = render(
    <StoredMessage message={{ ...answer("hello"), role: "user", model: null }} last={false} />,
  );
  expect(container.querySelector('[aria-live="off"]')).toHaveTextContent("hello");
});
