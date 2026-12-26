import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { UnderlineTabs, type UnderlineItem } from "./UnderlineTabs";

const ITEMS: UnderlineItem[] = [
  { key: "overview", to: "/projects/beacon", label: "Overview" },
  { key: "ledger", to: "/projects/beacon/ledger", label: "Ledger" },
  { key: "review", to: "/projects/beacon/review", label: "Review", count: 2, tone: "accent" },
  { key: "digest", to: "/projects/beacon/digest", label: "Digest", count: 0 },
];

function renderTabs(current: string, phone = false) {
  return render(
    <MemoryRouter>
      <UnderlineTabs label="Project sections" items={ITEMS} current={current} phone={phone} />
    </MemoryRouter>,
  );
}

test("the tabs are links in a named nav, and the open one is the current page", () => {
  renderTabs("ledger");

  const nav = screen.getByRole("navigation", { name: "Project sections" });
  expect(nav).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Ledger" })).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Ledger" })).toHaveAttribute("href", "/projects/beacon/ledger");
  expect(screen.getByRole("link", { name: "Overview" })).not.toHaveAttribute("aria-current");
});

test("a count is shown beside its label only when there is something to count", () => {
  renderTabs("overview");

  expect(screen.getByRole("link", { name: "Review 2" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Digest" })).toBeInTheDocument();
});

test("on a phone the open tab is centred in its strip, and the page stays where it is", () => {
  const scrollIntoView = vi.fn();
  Element.prototype.scrollIntoView = scrollIntoView;
  const rects = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    return this.tagName === "UL" ? new DOMRect(0, 900, 390, 44) : new DOMRect(600, 900, 80, 44);
  });
  try {
    renderTabs("review", true);

    expect(screen.getByRole("list").scrollLeft).toBe(445);
    expect(scrollIntoView).not.toHaveBeenCalled();
  } finally {
    rects.mockRestore();
    // jsdom has no scrollIntoView: put it back as it was.
    Reflect.deleteProperty(Element.prototype, "scrollIntoView");
  }
});

test("a big count is written with a thousands separator", () => {
  render(
    <MemoryRouter>
      <UnderlineTabs label="Sections" current="log" items={[{ key: "log", to: "/audit", label: "Audit log", count: 4821 }]} />
    </MemoryRouter>,
  );

  expect(screen.getByRole("link", { name: "Audit log 4,821" })).toBeInTheDocument();
});
