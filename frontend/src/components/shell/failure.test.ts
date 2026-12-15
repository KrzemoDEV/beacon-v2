import { ApiError } from "../../api/client";
import { failureLine, failureSentence } from "./failure";

const request = { method: "GET", path: "/api/auth/me" };

test("an error answer names the request and the status", () => {
  const error = new ApiError(503, "database is down", {
    method: "GET",
    path: "/api/sessions",
    statusText: "Service Unavailable",
  });
  expect(failureLine(error)).toBe("GET /api/sessions · 503 Service Unavailable");
  expect(failureSentence(error)).toBe("The server answered 503: database is down.");
});

test("a bare status line is not repeated after the number", () => {
  const error = new ApiError(502, "HTTP 502", { method: "GET", path: "/api/x" });
  expect(failureLine(error)).toBe("GET /api/x · 502");
  expect(failureSentence(error)).toBe("The server answered 502.");
});

test("a request that got no answer says what the browser said", () => {
  const error = new TypeError("Failed to fetch");
  expect(failureLine(error, request)).toBe("GET /api/auth/me · TypeError: Failed to fetch");
  expect(failureSentence(error)).toBe("The panel could not reach the server.");
});

test("a timeout is already a sentence", () => {
  const error = new ApiError(0, "The request timed out.", { code: "timeout", method: "GET", path: "/api/x" });
  expect(failureLine(error)).toBe("GET /api/x · The request timed out.");
  expect(failureSentence(error)).toBe("The request timed out.");
});

test("an ApiError without its request takes the one it is given", () => {
  expect(failureLine(new ApiError(500, "boom"), request)).toBe("GET /api/auth/me · 500");
});
