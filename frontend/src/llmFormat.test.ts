import {
  durationFraction,
  durationPace,
  formatCallTime,
  formatClock,
  formatCompact,
  formatDuration,
  formatPercent,
  formatCost,
  formatTokens,
  messageMeta,
  middleTruncate,
  shortModelName,
  tokensDetail,
  tokensSpoken,
  tokensTitle,
  webHref,
} from "./llmFormat";

test.each([
  [null, null],
  [0, "0 ms"],
  [340, "340 ms"],
  [999.4, "999 ms"],
  // 999.6 rounds up to a whole second: never "1000 ms".
  [999.6, "1.0 s"],
  [1234, "1.2 s"],
  [12_000, "12.0 s"],
  [59_960, "1 min 0 s"],
  [125_000, "2 min 5 s"],
  [-5, "0 ms"],
])("a duration of %s reads %s", (ms, text) => {
  expect(formatDuration(ms)).toBe(text);
});

test.each([
  [{ prompt_tokens: 1200, completion_tokens: 85 }, "1,200 → 85"],
  [{ prompt_tokens: 0, completion_tokens: 0 }, "0 → 0"],
  [{ prompt_tokens: null, completion_tokens: 85 }, "— → 85"],
  [{ prompt_tokens: 12, completion_tokens: null }, "12 → —"],
  [{ prompt_tokens: null, completion_tokens: null }, null],
])("tokens %j read %s", (tokens, text) => {
  expect(formatTokens(tokens)).toBe(text);
});

test("the total is a tooltip only when the provider reported it", () => {
  expect(tokensTitle({ total_tokens: 1285 })).toBe("1,285 tokens in total");
  expect(tokensTitle({ total_tokens: null })).toBeUndefined();
});

test("a call time reads day, month and the clock with seconds, in the given zone", () => {
  expect(formatCallTime("2026-11-27T14:31:07Z", "UTC")).toMatch(/^27 Nov,? 14:31:07$/);
  expect(formatCallTime("2026-11-27T23:59:59Z", "Asia/Tokyo")).toMatch(/^28 Nov,? 08:59:59$/);
});

test("a malformed time is shown as it came instead of breaking the table", () => {
  expect(formatCallTime("not a time")).toBe("not a time");
});

test.each([
  ["https://phoenix.example.test/projects/1", "https://phoenix.example.test/projects/1"],
  ["http://phoenix.example.test", "http://phoenix.example.test"],
  ["HTTPS://phoenix.example.test", "HTTPS://phoenix.example.test"],
  [null, null],
  ["", null],
  ["javascript:alert(1)", null],
  [" javascript:alert(1)", null],
  ["data:text/html,<b>x</b>", null],
  ["//phoenix.example.test", null],
  ["/relative/path", null],
  ["ftp://phoenix.example.test", null],
  ["java\nscript:alert(1)", null],
  ["x https://phoenix.example.test", null],
])("only an http(s) address becomes a link: %s", (url, href) => {
  expect(webHref(url)).toBe(href);
});

test.each([
  [0, "0"],
  [980, "980"],
  [4832, "4.83k"],
  [41_200, "41.2k"],
  [128_000, "128k"],
  // Three significant digits that round up to 1000 move to the next unit.
  [999_600, "1M"],
  [1_840_000, "1.84M"],
  [1_710_000, "1.71M"],
  [18_400_000, "18.4M"],
])("%s tokens read %s in a tile", (n, text) => {
  expect(formatCompact(n)).toBe(text);
});

test.each([
  [11, 214, "5.1"],
  [0, 214, "0"],
  [5, 100, "5"],
  [1, 3, "33.3"],
  [3, 3, "100"],
  // No calls, no rate: a tile shows a dash, not 0 %.
  [0, 0, null],
])("%s of %s calls is %s %%", (errors, total, text) => {
  expect(formatPercent(errors, total)).toBe(text);
});

test("the clock reads hours and minutes in the given zone", () => {
  expect(formatClock("2026-11-27T14:31:07Z", "UTC")).toBe("14:31");
  expect(formatClock("2026-11-27T23:59:59Z", "Asia/Tokyo")).toBe("08:59");
  expect(formatClock("not a time")).toBe("not a time");
});

test.each([
  [null, null],
  [0, "$0"],
  [0.0000213, "<$0.0001"],
  [0.00213, "$0.0021"],
  [1.5, "$1.50"],
])("a cost of %s reads as %s", (usd, text) => {
  expect(formatCost(usd)).toBe(text);
});

describe("the duration bar is on a log scale from 50 ms to 30 s", () => {
  test.each([
    [null, 0],
    [1, 0],
    [50, 0],
    [30_000, 1],
    [600_000, 1],
  ])("%s ms fills %s of the track", (ms, fraction) => {
    expect(durationFraction(ms)).toBe(fraction);
  });

  test("each tenfold step takes the same width, so 1.2 s is about half", () => {
    expect(durationFraction(1_225)).toBeCloseTo(0.5, 1);
    // 50 ms -> 500 ms and 500 ms -> 5 s are equal steps.
    expect(durationFraction(500) - durationFraction(50)).toBeCloseTo(
      durationFraction(5_000) - durationFraction(500),
      5,
    );
  });
});

describe("the bar is amber over 10 s and red for an error", () => {
  test.each([
    [{ status: "ok", duration_ms: 3_500 }, "normal"],
    [{ status: "ok", duration_ms: 10_000 }, "normal"],
    [{ status: "ok", duration_ms: 12_890 }, "slow"],
    [{ status: "error", duration_ms: 812 }, "error"],
    [{ status: "error", duration_ms: 30_012 }, "error"],
    // Not recorded: no bar at all, whatever the status.
    [{ status: "unknown", duration_ms: null }, "none"],
    [{ status: "error", duration_ms: null }, "none"],
  ] as const)("%j is %s", (call, pace) => {
    expect(durationPace(call)).toBe(pace);
  });
});

test.each([
  ["Say hello", "9 chars"],
  ["", "0 chars"],
  ["one\ntwo\nthree", "3 lines"],
  // A trailing line break is not a second line.
  ["a trailing line break\n", "21 chars"],
])("a message %j is described as %s", (text, meta) => {
  expect(messageMeta(text)).toBe(meta);
});

describe("the tokens of an opened call, in words", () => {
  test("in, out and the total the provider reported", () => {
    expect(
      tokensDetail({ prompt_tokens: 4620, completion_tokens: 212, total_tokens: 4832 }),
    ).toBe("4,620 in → 212 out · 4,832 total");
  });

  test("a side the server did not record is a dash on that side, and no total is left out", () => {
    expect(tokensDetail({ prompt_tokens: 18_240, completion_tokens: null, total_tokens: null })).toBe(
      "18,240 in → — out",
    );
  });

  test("nothing recorded is nothing", () => {
    expect(tokensDetail({ prompt_tokens: null, completion_tokens: null, total_tokens: null })).toBeNull();
  });
});

describe("the tokens of a row, for a screen reader", () => {
  test("say in and out in words, with the same thousands as the screen", () => {
    expect(tokensSpoken({ prompt_tokens: 4620, completion_tokens: 212 })).toBe("4,620 tokens in, 212 out");
  });

  test("a side that was not recorded is 'unknown', not a blank", () => {
    expect(tokensSpoken({ prompt_tokens: null, completion_tokens: 3 })).toBe("unknown tokens in, 3 out");
  });
});

describe("a model's short name for a chart label", () => {
  test.each([
    ["orchestrator", "orchestrator"],
    ["embed-small", "embed-small"],
    // Too long: the leading words are shortened, the one that tells the models apart is kept.
    ["orchestrator-fast", "orch-fast"],
    ["reviewer-large", "revi-large"],
  ])("%s reads %s", (name, short) => {
    expect(shortModelName(name, 12)).toBe(short);
  });

  test("a name that is still too long is cut in the middle, so both ends stay readable", () => {
    const short = shortModelName("claude-sonnet-4-20250514-thinking", 12);
    expect(short.length).toBeLessThanOrEqual(12);
    expect(short).toContain("…");
    expect(short.startsWith("clau")).toBe(true);
    expect(short.endsWith("ng")).toBe(true);
  });
});

test("an id is cut in the middle, with both ends", () => {
  expect(middleTruncate("8e1d4c02b7a2f90c3e5d61a0b4c7f2e9", 8, 4)).toBe("8e1d4c02…f2e9");
  expect(middleTruncate("short", 8, 4)).toBe("short");
});
