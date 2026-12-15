import { afterEach, beforeEach, vi } from "vitest";
import { ApiError, api, request, REQUEST_TIMEOUT_MS, retryRead } from "./client";

afterEach(() => vi.unstubAllGlobals());

function answer(status: number, body: unknown, headers: Record<string, string> = {}) {
  const fetchMock = vi.fn(() =>
    Promise.resolve(
      new Response(typeof body === "string" ? body : JSON.stringify(body), { status, statusText: "Reason", headers }),
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

async function failure(run: () => Promise<unknown>): Promise<ApiError> {
  try {
    await run();
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error("expected the request to fail");
}

test("an error answer keeps the status, the server's code and what was asked", async () => {
  answer(409, { detail: "The task is held", code: "task_held" });

  const error = await failure(() => api.releaseTask("t 1"));

  expect(error).toBeInstanceOf(ApiError);
  expect(error.message).toBe("The task is held");
  expect(error.status).toBe(409);
  expect(error.code).toBe("task_held");
  expect(error.method).toBe("POST");
  expect(error.path).toBe("/api/tasks/t%201/release");
  expect(error.statusText).toBe("Reason");
  expect(error.retryAfter).toBeNull();
});

test("an answer without a code or a JSON body still names the status", async () => {
  answer(502, "<html>Bad gateway</html>");

  const error = await failure(() => request("/api/x"));

  expect(error.message).toBe("HTTP 502");
  expect(error.code).toBeNull();
  expect(error.method).toBe("GET");
});

test("Retry-After becomes whole seconds to wait", async () => {
  answer(429, { detail: "Too many attempts" }, { "Retry-After": "42" });

  expect((await failure(() => api.login("x"))).retryAfter).toBe(42);
});

test("a Retry-After that is not a number of seconds is ignored", async () => {
  answer(503, { detail: "Later" }, { "Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT" });

  expect((await failure(() => request("/api/x"))).retryAfter).toBeNull();
});

// A fetch that never answers; it fails with the signal's reason when the signal fires, as a
// browser's does.
function silentFetch() {
  const fetchMock = vi.fn(
    (_path: string, init: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("the timeout", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  test("a read that is not answered in time is an ApiError that says to try again", async () => {
    silentFetch();
    const pending = failure(() => request("/api/x"));

    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    const error = await pending;

    expect(error.code).toBe("timeout");
    expect(error.status).toBe(0);
    expect(error.method).toBe("GET");
    expect(error.path).toBe("/api/x");
    expect(error.message).toMatch(/try again/);
  });

  test("a change that is not answered in time may have gone through, and the message says so", async () => {
    silentFetch();
    const pending = failure(() => api.login("x"));

    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);
    const error = await pending;

    expect(error.code).toBe("timeout");
    expect(error.method).toBe("POST");
    expect(error.message).toMatch(/may have gone through/);
    expect(error.message).not.toMatch(/Check the connection/);
  });

  test("nothing happens before the time is up", async () => {
    silentFetch();
    let settled = false;
    const pending = request("/api/x").catch(() => undefined).finally(() => (settled = true));

    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS - 1);
    expect(settled).toBe(false);

    await vi.advanceTimersByTimeAsync(1);
    await pending;
    expect(settled).toBe(true);
  });

  test("one call can ask for another time", async () => {
    silentFetch();
    const pending = failure(() => request("/api/x", { timeoutMs: 1_000 }));

    await vi.advanceTimersByTimeAsync(1_000);

    expect((await pending).code).toBe("timeout");
  });

  test("the time covers reading the body too", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((_path: string, init: RequestInit) =>
        Promise.resolve({
          ok: true,
          status: 200,
          json: () =>
            new Promise((_resolve, reject) => {
              init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
            }),
        } as unknown as Response),
      ),
    );
    const pending = failure(() => request("/api/x"));

    await vi.advanceTimersByTimeAsync(REQUEST_TIMEOUT_MS);

    expect((await pending).code).toBe("timeout");
  });

  test("an answer in time leaves no timer behind", async () => {
    answer(200, { ok: true });

    await request("/api/x");

    expect(vi.getTimerCount()).toBe(0);
  });

  test("a request the caller aborted is not reported as a timeout", async () => {
    silentFetch();
    const controller = new AbortController();
    const pending = request("/api/x", { signal: controller.signal });
    const outcome = expect(pending).rejects.toMatchObject({ name: "AbortError" });

    controller.abort();
    await outcome;
  });
});

test("only a network failure or a timeout is read again, twice at most", () => {
  const timeout = new ApiError(0, "slow", { code: "timeout" });

  expect(retryRead(0, new TypeError("Failed to fetch"))).toBe(true);
  expect(retryRead(1, timeout)).toBe(true);
  expect(retryRead(2, timeout)).toBe(false);
  expect(retryRead(0, new ApiError(500, "boom"))).toBe(false);
  expect(retryRead(0, new ApiError(404, "gone"))).toBe(false);
});
