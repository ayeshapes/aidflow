import { describe, expect, it } from "vitest";
import { ApiError } from "./client.js";
import { describeError } from "./errors.js";

const err = (status, code, message, retryAfter = null) => new ApiError(status, code, message, retryAfter);

describe("describeError", () => {
  it("keeps the backend message for every status", () => {
    for (const status of [401, 403, 404, 409, 422, 429, 500]) {
      expect(describeError(err(status, "X", "backend said this")).message).toBe("backend said this");
    }
  });

  it.each([
    [401, "Authentication failed"],
    [403, "Not allowed"],
    [409, "Conflict"],
    [422, "Check your input"],
    [429, "Too many requests"],
  ])("gives %i its own title", (status, title) => {
    expect(describeError(err(status, "X", "m")).title).toBe(title);
  });

  it("explains a 403 in terms of the role", () => {
    expect(describeError(err(403, "FORBIDDEN", "m")).hint).toMatch(/role does not allow/);
  });

  it("includes Retry-After on a 429", () => {
    expect(describeError(err(429, "RATE_LIMITED", "m", 30)).hint).toBe("Try again in 30 seconds.");
    expect(describeError(err(429, "RATE_LIMITED", "m", 1)).hint).toBe("Try again in 1 second.");
    expect(describeError(err(429, "RATE_LIMITED", "m", 0)).hint).toBe("Try again in 0 seconds.");
  });

  it("still says something useful on a 429 without Retry-After", () => {
    expect(describeError(err(429, "RATE_LIMITED", "m")).hint).toMatch(/wait a moment/);
  });

  it("separates unreachable server, server errors and other failures", () => {
    expect(describeError(err(0, "NETWORK_ERROR", "Cannot reach the server.")).title).toBe("Cannot reach the server");
    expect(describeError(err(503, "DB_UNAVAILABLE", "m")).title).toBe("Server error");
    expect(describeError(err(404, "NOT_FOUND", "m")).title).toBe("Request failed");
  });

  it("copes with something that is not an ApiError", () => {
    expect(describeError(new Error("boom")).message).toBe("boom");
    expect(describeError(undefined).message).toBe("Something went wrong.");
  });
});
