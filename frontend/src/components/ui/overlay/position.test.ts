import { placePopover } from "./position";

const VIEWPORT = { width: 1000, height: 800 };
const rect = (left: number, top: number, width = 100, height = 36) => ({ left, top, right: left + width, bottom: top + height });

test("it sits below its anchor, left edges aligned, when it fits", () => {
  const spot = placePopover({ anchor: rect(100, 100), panel: { width: 300, height: 200 }, viewport: VIEWPORT });

  expect(spot).toMatchObject({ placement: "below", top: 144, left: 100, width: 300 });
});

test("with no room below it flips above the anchor, its bottom edge a gap over the anchor's top", () => {
  const anchor = rect(100, 700);
  const spot = placePopover({ anchor, panel: { width: 300, height: 200 }, viewport: VIEWPORT });

  expect(spot.placement).toBe("above");
  expect(spot.top + 200).toBe(anchor.top - 8);
});

test("it stays below when it fits neither side but there is more room below, and gets a height cap", () => {
  const spot = placePopover({ anchor: rect(100, 300), panel: { width: 300, height: 900 }, viewport: VIEWPORT });

  expect(spot.placement).toBe("below");
  // 800 - 336 (anchor bottom) - 8 (gap) - 8 (margin)
  expect(spot.maxHeight).toBe(448);
});

test("it goes to the roomier side, capped, when neither side fits it", () => {
  const spot = placePopover({ anchor: rect(100, 600), panel: { width: 300, height: 900 }, viewport: VIEWPORT });

  expect(spot.placement).toBe("above");
  expect(spot.maxHeight).toBe(600 - 8 - 8);
  expect(spot.top).toBe(8);
});

test("a panel preferred above flips below when the top of the window is too close", () => {
  const spot = placePopover({
    anchor: rect(100, 50),
    panel: { width: 300, height: 200 },
    viewport: VIEWPORT,
    placement: "above",
  });

  expect(spot.placement).toBe("below");
});

test("align end lines the panel's right edge up with the anchor's", () => {
  const anchor = rect(700, 100, 200);
  const spot = placePopover({ anchor, panel: { width: 400, height: 100 }, viewport: VIEWPORT, align: "end" });

  expect(spot.left + 400).toBe(anchor.right);
});

test("it is moved back inside the window on both sides and never wider than it", () => {
  const right = placePopover({ anchor: rect(950, 100, 40), panel: { width: 400, height: 100 }, viewport: VIEWPORT });
  expect(right.left).toBe(VIEWPORT.width - 400 - 8);

  const left = placePopover({
    anchor: rect(0, 100, 40),
    panel: { width: 400, height: 100 },
    viewport: VIEWPORT,
    align: "end",
  });
  expect(left.left).toBe(8);

  const narrow = placePopover({ anchor: rect(10, 100), panel: { width: 400, height: 100 }, viewport: { width: 360, height: 800 } });
  expect(narrow).toMatchObject({ width: 344, left: 8 });
});
